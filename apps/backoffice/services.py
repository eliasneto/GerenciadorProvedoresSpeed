"""Camada de servicos do Backoffice: orquestracao das importacoes de planilha.

Cada `processar_*` recebe o arquivo enviado e o usuario, executa o fluxo
completo (leitura, auditoria, validacao quando aplicavel, execucao linha a
linha, geracao do relatorio) e devolve `(output, filename)` prontos para a
view transformar em HttpResponse. As views ficam responsaveis apenas por
HTTP: metodo/arquivo da requisicao, mensagens e redirecionamentos (PO-023,
ADR-005).
"""
import logging
import re
from collections import Counter
from io import BytesIO

import openpyxl
import pandas as pd
from django.db import transaction
from django.utils import timezone

from apps.backoffice.ajuda_cadastro_cliente_ixc import escrever_aba_ajuda
from apps.core.integration_audit import (
    _json_safe,
    adicionar_itens_auditoria,
    dataframe_to_records,
    registrar_auditoria_integracao,
)
from apps.core.models import IntegrationAudit
from apps.integracoes.ixc.services.cadastrar_cliente_ixc import (
    detectar_cnpj_duplicado_na_planilha,
    executar_cadastro_cliente_ixc,
    limpar_texto,
    mensagem_consulta_indisponivel,
    resolver_cidade_ixc,
    somente_digitos,
    validar_linha_pre_envio,
    verificar_duplicidade_ixc,
)
from apps.integracoes.ixc.services.cria_atendimento_ixc import (
    executar_abertura_atendimento,
    validar_tipo_processo,
)
from apps.integracoes.ixc.services.cria_login_atendimento import executar_cadastro_ixc
from apps.integracoes.ixc.client import IXCClient
from scripts.integracoes.ixc_finalizacao_service import IXCConsultaIndisponivelError

logger = logging.getLogger(__name__)

CADASTRO_CLIENTE_IXC_INTEGRATION = "cadastro_cliente_ixc"

# Cada linha consulta o IXC (duplicidade) dentro da propria requisicao web: planilha
# grande prende o worker por horas e, lida inteira, esgota a memoria do servidor
# (15/12/2026: aba formatada ate o fim do Excel = 1.048.451 linhas lidas).
LIMITE_LINHAS_CADASTRO_CLIENTE_IXC = 2000
# De quantas em quantas linhas a leitura da planilha informa o andamento para a tela.
INTERVALO_PROGRESSO_LEITURA = 10000

ACAO_VALIDACAO = "validacao_planilha"
DECISAO_CADASTRAR = "cadastrar"
DECISAO_NAO_CADASTRAR = "nao_cadastrar"

# Situacao de cada linha da planilha, gravada nos itens da auditoria da validacao (RN-074).
LINHA_PRONTA = "pronto"
LINHA_ERRO = "erro"
LINHA_JA_EXISTE = "ja_existe"
LINHA_JA_CADASTRADA = "ja_cadastrado"  # criada em envio anterior da mesma planilha
LINHA_CADASTRADA = "sucesso"

COLUNA_STATUS = "Status_Cadastro"
COLUNA_MOTIVO = "Motivo"
COLUNA_ID_IXC = "ID_IXC"
# Descartadas na leitura quando o usuario reenvia uma planilha de resultado (atual ou antiga).
COLUNAS_DE_RESULTADO = {
    COLUNA_STATUS, COLUNA_MOTIVO, COLUNA_ID_IXC,
    "Status_Validacao", "Erros_Validacao", "Status_Importacao", "Mensagem_Importacao",
}
STATUS_CADASTRADO = "CADASTRADO"
STATUS_PLANILHA = {
    LINHA_CADASTRADA: STATUS_CADASTRADO,
    LINHA_JA_CADASTRADA: STATUS_CADASTRADO,
    LINHA_ERRO: "ERRO: CORRIGIR",
    LINHA_JA_EXISTE: "JÁ EXISTE NO IXC",
    LINHA_PRONTA: "PRONTO: NÃO CADASTRADO",
}
CORES_STATUS_PLANILHA = {
    LINHA_CADASTRADA: ("#DCFCE7", "#166534"),
    LINHA_ERRO: ("#FEE2E2", "#991B1B"),
    LINHA_JA_EXISTE: ("#FEF3C7", "#92400E"),
    LINHA_PRONTA: ("#DBEAFE", "#1E40AF"),
}

# Colunas que a validacao cita no inicio de cada mensagem de erro (validar_linha_pre_envio).
COLUNAS_VALIDADAS = {
    "Razao_Social", "CNPJ_CPF", "CEP", "Endereco", "Numero", "Bairro", "Cidade_ID_IXC", "Email", "Telefone",
    "Tipo_Cliente_ID", "Tipo_Assinante_ID", "Filial_ID", "Tipo_Localidade", "Tipo_Cliente_Fiscal", "Ativo",
    "Confirmar_Cadastro",
}


class PlanilhaCadastroClienteForaDoLimiteError(ValueError):
    """Planilha com mais clientes que o limite: recusada antes de qualquer processamento."""


class DecisaoCadastroClienteError(ValueError):
    """Decisao de cadastro que nao pode ser aceita (validacao inexistente, de outro usuario ou ja decidida)."""


def _formatar_quantidade(numero):
    return f"{numero:,}".replace(",", ".")


def serializar_linha_para_auditoria(dataframe, index):
    return {str(k).strip(): dataframe.at[index, k] for k in dataframe.columns}


def _ler_planilha_com_fallback(arquivo):
    """Le Excel ou CSV, com fallback de encoding latin1 quando utf-8 falha."""
    if arquivo.name.lower().endswith(".csv"):
        try:
            return pd.read_csv(arquivo, sep=None, engine="python", encoding="utf-8")
        except UnicodeDecodeError:
            arquivo.seek(0)
            return pd.read_csv(arquivo, sep=None, engine="python", encoding="latin1")

    try:
        return pd.read_excel(arquivo)
    except ValueError:
        arquivo.seek(0)
        try:
            return pd.read_csv(arquivo, sep=None, engine="python", encoding="utf-8")
        except UnicodeDecodeError:
            arquivo.seek(0)
            return pd.read_csv(arquivo, sep=None, engine="python", encoding="latin1")


def _normalizar_nome_coluna(coluna):
    return re.sub(r"\s*\*\s*$", "", str(coluna).replace("﻿", "").strip())


def ler_dataframe_upload(arquivo):
    """Le a planilha e normaliza nomes de coluna (remove BOM/espacos/asterisco de obrigatoriedade)."""
    df = _ler_planilha_com_fallback(arquivo).copy()
    df.columns = [_normalizar_nome_coluna(coluna) for coluna in df.columns]
    return df


def _valor_preenchido(valor):
    if valor is None:
        return False
    if isinstance(valor, float) and pd.isna(valor):
        return False
    return str(valor).strip() != ""


def _contar_clientes_excel(arquivo, ao_avancar=None):
    """Percorre so a coluna Razao_Social em modo streaming, sem carregar a planilha na memoria.

    Retorna (linhas_no_arquivo, linhas_com_cliente, ultima_linha_com_cliente) ou None quando o
    arquivo nao e .xlsx legivel pelo openpyxl ou nao tem a coluna (o fluxo normal trata o erro).
    ao_avancar(linha_leitura, linhas_estimadas, clientes_encontrados) e chamado a cada
    INTERVALO_PROGRESSO_LEITURA linhas.
    """
    try:
        workbook = openpyxl.load_workbook(arquivo, read_only=True, data_only=True)
    except Exception:
        return None
    try:
        worksheet = workbook.worksheets[0]
        cabecalho = next(worksheet.iter_rows(min_row=1, max_row=1, values_only=True), ())
        nomes = [_normalizar_nome_coluna(coluna).lower() for coluna in cabecalho]
        if "razao_social" not in nomes:
            return None
        coluna = nomes.index("razao_social") + 1
        # Dimensao gravada no arquivo (pode faltar): so serve de estimativa para a barra.
        linhas_estimadas = max((worksheet.max_row or 0) - 1, 0)

        linhas_no_arquivo = 0
        linhas_com_cliente = 0
        ultima_linha_com_cliente = 1
        celulas = worksheet.iter_rows(min_row=2, min_col=coluna, max_col=coluna, values_only=True)
        for numero_linha, (valor,) in enumerate(celulas, start=2):
            linhas_no_arquivo += 1
            if _valor_preenchido(valor):
                linhas_com_cliente += 1
                ultima_linha_com_cliente = numero_linha
            if ao_avancar and linhas_no_arquivo % INTERVALO_PROGRESSO_LEITURA == 0:
                ao_avancar(numero_linha, linhas_estimadas, linhas_com_cliente)
        return linhas_no_arquivo, linhas_com_cliente, ultima_linha_com_cliente
    finally:
        workbook.close()


def _mensagem_limite_excedido(linhas_com_cliente, linhas_no_arquivo):
    mensagem = (
        f"A planilha tem {_formatar_quantidade(linhas_com_cliente)} clientes "
        f"(linhas com Razao_Social preenchida). O limite e "
        f"{_formatar_quantidade(LIMITE_LINHAS_CADASTRO_CLIENTE_IXC)} por envio: "
        "divida a planilha em arquivos menores e envie um de cada vez."
    )
    if linhas_no_arquivo > linhas_com_cliente:
        mensagem += (
            f" O arquivo tem {_formatar_quantidade(linhas_no_arquivo)} linhas ao todo; "
            "linhas sem cliente (vazias, formatadas ou so com formula) sao ignoradas."
        )
    return mensagem


def ler_planilha_cadastro_clientes_ixc(arquivo, ao_avancar=None):
    """Le a planilha do cadastro de clientes IXC mantendo so as linhas com cliente (Razao_Social).

    Recusa com PlanilhaCadastroClienteForaDoLimiteError quando passa de
    LIMITE_LINHAS_CADASTRO_CLIENTE_IXC. No .xlsx a contagem e feita antes de montar o
    DataFrame, e a leitura para na ultima linha com cliente: linhas vazias ou com
    formula ate o fim da aba nao chegam a ser carregadas.

    Retorna (df, resumo) com resumo = {"linhas_no_arquivo", "linhas_com_cliente"}.
    ao_avancar(fase, **dados) informa o andamento da leitura (fases "leitura" e "carregando").
    O indice do df e o da planilha (linha_numero = indice + 2), igual ao fluxo anterior.
    """
    contagem = None
    if not arquivo.name.lower().endswith(".csv"):
        avancar_leitura = None
        if ao_avancar:
            def avancar_leitura(linha_leitura, linhas_estimadas, clientes_encontrados):
                ao_avancar(
                    "leitura", linha_leitura=linha_leitura, linhas_estimadas=linhas_estimadas,
                    clientes_encontrados=clientes_encontrados,
                )
        contagem = _contar_clientes_excel(arquivo, ao_avancar=avancar_leitura)
        arquivo.seek(0)

    if contagem is not None:
        linhas_no_arquivo, linhas_com_cliente, ultima_linha_com_cliente = contagem
        if linhas_com_cliente > LIMITE_LINHAS_CADASTRO_CLIENTE_IXC:
            raise PlanilhaCadastroClienteForaDoLimiteError(
                _mensagem_limite_excedido(linhas_com_cliente, linhas_no_arquivo)
            )
        if ao_avancar:
            ao_avancar(
                "carregando", linhas_no_arquivo=linhas_no_arquivo, linhas_com_cliente=linhas_com_cliente,
            )
        df = pd.read_excel(arquivo, nrows=ultima_linha_com_cliente - 1)
        df.columns = [_normalizar_nome_coluna(coluna) for coluna in df.columns]
    else:
        df = ler_dataframe_upload(arquivo)
        linhas_no_arquivo = len(df)

    coluna_razao = next((c for c in df.columns if str(c).lower() == "razao_social"), None)
    if coluna_razao is None:
        df = df.iloc[0:0]
    else:
        df = df[df[coluna_razao].map(_valor_preenchido)].copy()
        if coluna_razao != "Razao_Social":
            df = df.rename(columns={coluna_razao: "Razao_Social"})

    linhas_com_cliente = len(df)
    if linhas_com_cliente > LIMITE_LINHAS_CADASTRO_CLIENTE_IXC:
        raise PlanilhaCadastroClienteForaDoLimiteError(
            _mensagem_limite_excedido(linhas_com_cliente, linhas_no_arquivo)
        )
    return df, {"linhas_no_arquivo": linhas_no_arquivo, "linhas_com_cliente": linhas_com_cliente}


def buscar_opcoes_ixc(endpoint, campo_nome="nome", limite=200):
    payload = {
        "qtype": "id",
        "query": "0",
        "oper": ">",
        "page": "1",
        "rp": str(limite),
        "sortname": "id",
        "sortorder": "asc",
    }
    try:
        status_code, body = IXCClient().listar(endpoint, payload)
        if status_code != 200 or not isinstance(body, dict):
            return []
        registros = body.get("registros") or []
        return [
            (str(r.get("id") or "").strip(), str(r.get(campo_nome) or r.get("nome") or r.get("razao") or "").strip())
            for r in registros
            if str(r.get("id") or "").strip()
        ]
    except Exception:
        logger.exception("Falha ao buscar opcoes de %s no IXC.", endpoint)
        return []


def processar_cotacao_import(arquivo, usuario):
    """Retorna (output: BytesIO, filename: str, sucessos: int, falhas: int)."""
    df = pd.read_excel(arquivo)
    itens_importados = dataframe_to_records(df)
    registrar_auditoria_integracao(
        integration="logins_ixc",
        action="importacao_planilha",
        usuario=usuario,
        arquivo_nome=arquivo.name,
        total_registros=len(itens_importados),
        detalhes={"colunas": list(df.columns)},
        itens=itens_importados,
    )
    df["Status_Importacao"] = ""
    df["Mensagem_Importacao"] = ""
    df["ID_IXC"] = ""

    sucessos = 0
    falhas = 0
    itens_execucao = []

    for index, linha in df.iterrows():
        if pd.notna(linha.get("Login_Login")):
            resultado = executar_cadastro_ixc(linha)
            if len(resultado) == 3:
                status, mensagem, id_ixc = resultado
            else:
                status, mensagem = resultado
                id_ixc = ""

            if status:
                sucessos += 1
                df.at[index, "Status_Importacao"] = "SUCESSO"
            else:
                falhas += 1
                df.at[index, "Status_Importacao"] = "ERRO"

            df.at[index, "Mensagem_Importacao"] = mensagem
            df.at[index, "ID_IXC"] = id_ixc or ""
            itens_execucao.append(
                {
                    "linha_numero": index + 2,
                    "status": "sucesso" if status else "erro",
                    "mensagem": mensagem,
                    "id_ixc": id_ixc or "",
                    "dados_json": serializar_linha_para_auditoria(df, index),
                }
            )

    registrar_auditoria_integracao(
        integration="logins_ixc",
        action="execucao_integracao",
        usuario=usuario,
        arquivo_nome=arquivo.name,
        total_registros=sucessos + falhas,
        total_sucessos=sucessos,
        total_erros=falhas,
        detalhes={"colunas": list(df.columns)},
        itens=itens_execucao,
    )

    output = BytesIO()
    with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
        df.to_excel(writer, index=False, sheet_name="Resultado_Processamento")
        worksheet = writer.sheets["Resultado_Processamento"]
        for col_num, _ in enumerate(df.columns.values):
            worksheet.set_column(col_num, col_num, 22)

    return output, "Relatorio_Importacao_IXC.xlsx", sucessos, falhas


def processar_atendimento_import(arquivo, usuario):
    """Retorna (output: BytesIO, filename: str)."""
    # Usa ler_dataframe_upload (nao _ler_planilha_com_fallback) porque o modelo
    # baixado em download_modelo_atendimento grava os cabecalhos obrigatorios com
    # sufixo "*" (ex.: "Cliente_ID*"). Sem a normalizacao, linha.get("Cliente_ID")
    # nunca encontra a coluna, indices_com_cliente fica vazio e a planilha volta
    # sem erro mas sem nenhum atendimento processado.
    df = ler_dataframe_upload(arquivo)

    itens_importados = dataframe_to_records(df)
    registrar_auditoria_integracao(
        integration="atendimento_ixc",
        action="importacao_planilha",
        usuario=usuario,
        arquivo_nome=arquivo.name,
        total_registros=len(itens_importados),
        detalhes={"colunas": list(df.columns)},
        itens=itens_importados,
    )
    df["Status_Importacao"] = ""
    df["Mensagem_Importacao"] = ""
    df["ID_IXC"] = ""

    # --- Fase 1: validar todos os registros antes de chamar a API ---
    indices_com_cliente = [
        index for index, linha in df.iterrows()
        if pd.notna(linha.get("Cliente_ID"))
    ]
    erros_validacao = {}
    for index in indices_com_cliente:
        ok, msg_erro = validar_tipo_processo(df.loc[index])
        if not ok:
            erros_validacao[index] = msg_erro

    if erros_validacao:
        for index in indices_com_cliente:
            if index in erros_validacao:
                df.at[index, "Status_Importacao"] = "ERRO_VALIDACAO"
                df.at[index, "Mensagem_Importacao"] = erros_validacao[index]
            else:
                df.at[index, "Status_Importacao"] = "NAO_ENVIADO"
                df.at[index, "Mensagem_Importacao"] = (
                    "Nao enviado: outro registro da planilha tem divergencia de validacao."
                )

        itens_validacao = [
            {
                "linha_numero": index + 2,
                "status": "erro" if index in erros_validacao else "bloqueado",
                "mensagem": df.at[index, "Mensagem_Importacao"],
                "id_ixc": "",
                "dados_json": serializar_linha_para_auditoria(df, index),
            }
            for index in indices_com_cliente
        ]
        registrar_auditoria_integracao(
            integration="atendimento_ixc",
            action="validacao_bloqueada",
            usuario=usuario,
            arquivo_nome=arquivo.name,
            total_registros=len(indices_com_cliente),
            total_sucessos=0,
            total_erros=len(erros_validacao),
            detalhes={
                "colunas": list(df.columns),
                "motivo": "Divergencia entre Tipo_Processo e Workflow_ID em um ou mais registros.",
            },
            itens=itens_validacao,
        )

        output = BytesIO()
        with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
            df.to_excel(writer, index=False, sheet_name="Resultado_OS")
            worksheet = writer.sheets["Resultado_OS"]
            for col_num, _ in enumerate(df.columns.values):
                worksheet.set_column(col_num, col_num, 22)
        return output, "Relatorio_OS_IXC.xlsx"

    # --- Fase 2: todos passaram — enviar para a API ---
    sucessos = 0
    falhas = 0
    itens_execucao = []

    for index in indices_com_cliente:
        status, mensagem = executar_abertura_atendimento(
            df.loc[index],
            usuario_sistema=usuario,
        )

        if status:
            sucessos += 1
            df.at[index, "Status_Importacao"] = "SUCESSO"
        else:
            falhas += 1
            df.at[index, "Status_Importacao"] = "ERRO"

        df.at[index, "Mensagem_Importacao"] = mensagem
        itens_execucao.append(
            {
                "linha_numero": index + 2,
                "status": "sucesso" if status else "erro",
                "mensagem": mensagem,
                "id_ixc": "",
                "dados_json": serializar_linha_para_auditoria(df, index),
            }
        )

    registrar_auditoria_integracao(
        integration="atendimento_ixc",
        action="execucao_integracao",
        usuario=usuario,
        arquivo_nome=arquivo.name,
        total_registros=sucessos + falhas,
        total_sucessos=sucessos,
        total_erros=falhas,
        detalhes={"colunas": list(df.columns)},
        itens=itens_execucao,
    )

    output = BytesIO()
    with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
        df.to_excel(writer, index=False, sheet_name="Resultado_OS")
        worksheet = writer.sheets["Resultado_OS"]
        for col_num, _ in enumerate(df.columns.values):
            worksheet.set_column(col_num, col_num, 22)

    return output, "Relatorio_OS_IXC.xlsx"


def _registrar_progresso_cadastro(audit, execucao_id, **progresso):
    """Grava a etapa/linha atual na auditoria da importacao para a tela acompanhar (polling)."""
    if not execucao_id:
        return
    audit.progresso_atual = progresso
    audit.save(update_fields=["progresso_atual"])


def _linhas_para_cadastro(df):
    """Linhas da planilha prontas para gravar em JSON e enviar ao IXC, com o numero real da linha.

    Uma celula vazia faz o pandas ler a coluna inteira como decimal: o ID 3 vira 3.0 e, sem o
    ponto, 30. Sem voltar para inteiro, o erro de uma linha estragaria as linhas corretas.
    """
    linhas = dataframe_to_records(df)
    for linha in linhas:
        linha["dados_json"] = {
            coluna: int(valor) if isinstance(valor, float) and valor.is_integer() else valor
            for coluna, valor in linha["dados_json"].items()
        }
    return linhas


def _permite_duplicidade(dados):
    return limpar_texto(dados.get("Permitir_Duplicidade")).upper() in {"SIM", "S", "TRUE", "1"}


def _classificar_linha_cadastro(dados, erro_duplicado_planilha, ids_tipo_cliente, ids_filial, cidades):
    """Retorna (status, motivo, cliente_ixc_id) da linha, sem gravar nada no IXC."""
    erros = validar_linha_pre_envio(dados, ids_tipo_cliente, ids_filial)

    cidade_id = limpar_texto(dados.get("Cidade_ID_IXC"))
    if cidade_id:
        if cidade_id not in cidades:
            try:
                cidades[cidade_id] = resolver_cidade_ixc(cidade_id)[2]
            except IXCConsultaIndisponivelError as exc:
                # Fora do cache: a proxima linha com a mesma cidade tenta de novo.
                erros.append(mensagem_consulta_indisponivel(exc))
        if cidades.get(cidade_id):
            erros.append(cidades[cidade_id])

    duplicidade_ixc = None
    if not _permite_duplicidade(dados):
        if erro_duplicado_planilha:
            erros.append(erro_duplicado_planilha)
        razao_social = limpar_texto(dados.get("Razao_Social"))
        documento = somente_digitos(dados.get("CNPJ_CPF"))
        if razao_social and documento:
            try:
                duplicidade_ixc = verificar_duplicidade_ixc(razao_social, documento)
            except IXCConsultaIndisponivelError as exc:
                erros.append(mensagem_consulta_indisponivel(exc))

    if duplicidade_ixc:
        mensagem, cliente_ixc_id = duplicidade_ixc
        return LINHA_JA_EXISTE, " | ".join([mensagem, *erros]), cliente_ixc_id
    if erros:
        return LINHA_ERRO, " | ".join(erros), ""
    return LINHA_PRONTA, "", ""


def _contar_linhas_validacao(audit_validacao):
    contagem = Counter(audit_validacao.items.values_list("status", flat=True))
    return {
        "total": audit_validacao.total_registros,
        "prontos": contagem[LINHA_PRONTA],
        "erros": contagem[LINHA_ERRO],
        "ja_existentes": contagem[LINHA_JA_EXISTE],
        "ja_cadastrados": contagem[LINHA_JA_CADASTRADA],
        "cadastrados": contagem[LINHA_CADASTRADA],
    }


def validar_planilha_cadastro_clientes_ixc(arquivo, usuario, execucao_id):
    """Etapa 1 (RN-074): valida todas as linhas e grava o resultado, sem criar nada no IXC.

    Retorna o dict de contadores que a tela mostra para o usuario decidir. O envio ao IXC so
    acontece em cadastrar_clientes_validados_ixc, com as mesmas linhas gravadas aqui.
    Levanta PlanilhaCadastroClienteForaDoLimiteError quando a planilha passa do limite.
    """
    if IntegrationAudit.objects.filter(
        integration=CADASTRO_CLIENTE_IXC_INTEGRATION, execucao_id=execucao_id
    ).exists():
        raise DecisaoCadastroClienteError("Esta planilha ja foi enviada. Atualize a pagina e envie de novo.")

    # A auditoria da importacao e aberta antes da leitura para a tela acompanhar tambem a
    # leitura (planilha grande leva mais de 1 minuto so para ser percorrida).
    audit_importacao = registrar_auditoria_integracao(
        integration=CADASTRO_CLIENTE_IXC_INTEGRATION,
        action="importacao_planilha",
        usuario=usuario,
        arquivo_nome=arquivo.name,
        execucao_id=execucao_id,
    )
    _registrar_progresso_cadastro(audit_importacao, execucao_id, fase="leitura", linha_leitura=0)

    def ao_avancar_leitura(fase, **dados):
        _registrar_progresso_cadastro(audit_importacao, execucao_id, fase=fase, **dados)

    try:
        df, resumo = ler_planilha_cadastro_clientes_ixc(arquivo, ao_avancar=ao_avancar_leitura)
    except PlanilhaCadastroClienteForaDoLimiteError as exc:
        audit_importacao.action = "planilha_recusada_limite"
        audit_importacao.detalhes_json = {"motivo": str(exc)}
        audit_importacao.save(update_fields=["action", "detalhes_json"])
        raise

    linhas = _linhas_para_cadastro(df)
    total_clientes = len(linhas)
    audit_importacao.total_registros = total_clientes
    audit_importacao.detalhes_json = _json_safe({"colunas": list(df.columns), **resumo})
    audit_importacao.save(update_fields=["total_registros", "detalhes_json"])
    adicionar_itens_auditoria(audit_importacao, linhas)
    _registrar_progresso_cadastro(
        audit_importacao, execucao_id, fase="preparando", total=total_clientes, **resumo
    )

    opcoes_tipo_cliente = buscar_opcoes_ixc("tipo_cliente", campo_nome="tipo_cliente")
    opcoes_filial = buscar_opcoes_ixc("filial")
    ids_tipo_cliente = {id_ for id_, _ in opcoes_tipo_cliente} or None
    ids_filial = {id_ for id_, _ in opcoes_filial} or None

    # detectar_cnpj_duplicado_na_planilha usa a posicao na lista como indice da planilha (e para
    # citar as linhas na mensagem): linhas sem cliente ou ja cadastradas entram como {}.
    linhas_planilha = [{} for _ in range(linhas[-1]["linha_numero"] - 1 if linhas else 0)]
    for linha in linhas:
        if limpar_texto(linha["dados_json"].get(COLUNA_STATUS)).upper() != STATUS_CADASTRADO:
            linhas_planilha[linha["linha_numero"] - 2] = linha["dados_json"]
    erros_cnpj_duplicado = detectar_cnpj_duplicado_na_planilha(linhas_planilha)

    colunas = [c for c in map(str, df.columns) if c not in COLUNAS_DE_RESULTADO]
    cidades = {}
    itens = []
    prontos = com_erro = 0

    for posicao, linha in enumerate(linhas, start=1):
        dados = linha["dados_json"]
        _registrar_progresso_cadastro(
            audit_importacao, execucao_id, fase="validacao", posicao=posicao, total=total_clientes,
            linha_atual=linha["linha_numero"], razao_social=limpar_texto(dados.get("Razao_Social"))[:80],
            ok=prontos, erros=com_erro, **resumo,
        )
        dados_cliente = {coluna: dados.get(coluna) for coluna in colunas}
        if limpar_texto(dados.get(COLUNA_STATUS)).upper() == STATUS_CADASTRADO:
            status = LINHA_JA_CADASTRADA
            motivo = "Cliente cadastrado em um envio anterior; linha ignorada neste envio."
            cliente_ixc_id = limpar_texto(dados.get(COLUNA_ID_IXC))
        else:
            status, motivo, cliente_ixc_id = _classificar_linha_cadastro(
                dados_cliente, erros_cnpj_duplicado.get(linha["linha_numero"] - 2),
                ids_tipo_cliente, ids_filial, cidades,
            )
            if status == LINHA_PRONTA:
                prontos += 1
            else:
                com_erro += 1
        itens.append(
            {
                "linha_numero": linha["linha_numero"],
                "status": status,
                "mensagem": motivo,
                "dados_json": {**dados_cliente, COLUNA_ID_IXC: cliente_ixc_id},
            }
        )

    with transaction.atomic():
        audit_validacao = registrar_auditoria_integracao(
            integration=CADASTRO_CLIENTE_IXC_INTEGRATION,
            action=ACAO_VALIDACAO,
            usuario=usuario,
            arquivo_nome=arquivo.name,
            total_registros=total_clientes,
            total_erros=com_erro,
            detalhes={
                "colunas": colunas, "decisao": None, **resumo,
                # Guardadas para a aba de ajuda da planilha de resultado, sem consultar o IXC de novo.
                "opcoes_tipo_cliente": opcoes_tipo_cliente, "opcoes_filial": opcoes_filial,
            },
            itens=itens,
            execucao_id=execucao_id,
        )
    return _contar_linhas_validacao(audit_validacao)


def _obter_validacao_do_usuario(execucao_id, usuario, bloquear=False):
    """Validacao gravada na etapa 1. So quem enviou a planilha pode decidir ou baixar o resultado."""
    consulta = IntegrationAudit.objects.filter(
        integration=CADASTRO_CLIENTE_IXC_INTEGRATION, action=ACAO_VALIDACAO,
        execucao_id=execucao_id or "", usuario=usuario,
    )
    if bloquear:
        consulta = consulta.select_for_update()
    audit_validacao = consulta.first()
    if audit_validacao is None:
        raise DecisaoCadastroClienteError("Validacao nao encontrada. Envie a planilha novamente.")
    return audit_validacao


def registrar_decisao_cadastro_clientes_ixc(execucao_id, usuario, decisao):
    """Grava quem decidiu, quando e o que. Cada validacao aceita uma unica decisao (clique duplo)."""
    with transaction.atomic():
        audit_validacao = _obter_validacao_do_usuario(execucao_id, usuario, bloquear=True)
        detalhes = audit_validacao.detalhes_json or {}
        if detalhes.get("decisao"):
            raise DecisaoCadastroClienteError(
                "Esta planilha ja teve uma decisao registrada. Baixe a planilha de resultado."
            )
        detalhes.update(
            decisao=decisao, decidido_por=usuario.get_username(), decidido_em=timezone.now().isoformat()
        )
        audit_validacao.detalhes_json = detalhes
        audit_validacao.save(update_fields=["detalhes_json"])
    return audit_validacao


def cadastrar_clientes_validados_ixc(execucao_id, usuario):
    """Etapa 2 (RN-074): cria no IXC somente as linhas prontas, apos a autorizacao do usuario.

    O resultado e gravado linha a linha: se o processo cair no meio, a planilha de resultado
    ainda mostra o que foi criado.
    """
    audit_validacao = registrar_decisao_cadastro_clientes_ixc(execucao_id, usuario, DECISAO_CADASTRAR)
    audit_importacao = IntegrationAudit.objects.get(
        integration=CADASTRO_CLIENTE_IXC_INTEGRATION, action="importacao_planilha", execucao_id=execucao_id
    )
    prontos = list(audit_validacao.items.filter(status=LINHA_PRONTA))
    sucessos = 0
    falhas = 0
    itens_execucao = []

    for posicao, item in enumerate(prontos, start=1):
        dados = item.dados_json
        _registrar_progresso_cadastro(
            audit_importacao, execucao_id, fase="envio", posicao=posicao, total=len(prontos),
            linha_atual=item.linha_numero, razao_social=limpar_texto(dados.get("Razao_Social"))[:80],
            ok=sucessos, erros=falhas,
        )
        try:
            criado, mensagem, cliente_ixc_id = executar_cadastro_cliente_ixc(dados, usuario_sistema=usuario)
        except Exception as exc_linha:
            logger.exception("Falha ao cadastrar a linha %s no IXC.", item.linha_numero)
            criado, mensagem, cliente_ixc_id = False, f"Erro inesperado ao processar linha: {exc_linha}", ""

        if criado:
            sucessos += 1
            item.status = LINHA_CADASTRADA
        else:
            falhas += 1
            ja_existe = cliente_ixc_id and not _permite_duplicidade(dados)
            item.status = LINHA_JA_EXISTE if ja_existe else LINHA_ERRO
        item.mensagem = mensagem
        item.dados_json = {**dados, COLUNA_ID_IXC: cliente_ixc_id or ""}
        item.save(update_fields=["status", "mensagem", "dados_json"])
        itens_execucao.append(
            {
                "linha_numero": item.linha_numero,
                "status": "sucesso" if criado else "erro",
                "mensagem": mensagem,
                "dados_json": item.dados_json,
            }
        )

    registrar_auditoria_integracao(
        integration=CADASTRO_CLIENTE_IXC_INTEGRATION,
        action="execucao_integracao",
        usuario=usuario,
        arquivo_nome=audit_validacao.arquivo_nome,
        total_registros=sucessos + falhas,
        total_sucessos=sucessos,
        total_erros=falhas,
        detalhes={"colunas": audit_validacao.detalhes_json["colunas"]},
        itens=itens_execucao,
        execucao_id=execucao_id,
    )


def _colunas_com_problema(motivo):
    """Retorna {coluna: situacao} para destacar na planilha as celulas citadas no motivo."""
    colunas = {}
    for mensagem in (motivo or "").split(" | "):
        if mensagem.startswith("Cliente ja existente no IXC"):
            coluna = "Razao_Social" if "pelo campo razao social" in mensagem else "CNPJ_CPF"
            colunas.setdefault(coluna, LINHA_JA_EXISTE)
            continue
        coluna = mensagem.split(" ", 1)[0]
        coluna = "CNPJ_CPF" if coluna in {"CPF", "CNPJ"} else coluna
        if coluna in COLUNAS_VALIDADAS:
            colunas[coluna] = LINHA_ERRO
    return colunas


def _destacar_celulas_com_problema(workbook, worksheet, df, problemas_por_linha):
    """Pinta a celula com problema e o titulo da coluna; celula vazia fica so com o fundo."""
    formatos = {
        LINHA_ERRO: workbook.add_format({"bg_color": "#FEE2E2", "font_color": "#DC2626", "bold": True, "border": 1, "border_color": "#DC2626"}),
        LINHA_JA_EXISTE: workbook.add_format({"bg_color": "#FEF3C7", "font_color": "#92400E", "bold": True}),
    }
    formato_titulo = workbook.add_format({"bg_color": "#DC2626", "font_color": "#FFFFFF", "bold": True, "border": 1})
    posicoes = {coluna: posicao for posicao, coluna in enumerate(df.columns)}
    for linha, problemas in enumerate(problemas_por_linha):
        for coluna, situacao in problemas.items():
            posicao = posicoes[coluna]
            valor = df.iat[linha, posicao]
            if not limpar_texto(valor):
                worksheet.write_blank(linha + 1, posicao, None, formatos[situacao])
            elif isinstance(valor, str):
                worksheet.write_string(linha + 1, posicao, valor, formatos[situacao])
            else:
                worksheet.write(linha + 1, posicao, valor, formatos[situacao])
            if situacao == LINHA_ERRO:
                worksheet.write(0, posicao, coluna, formato_titulo)


def gerar_planilha_resultado_cadastro_clientes_ixc(execucao_id, usuario):
    """Planilha unica com todas as linhas e a situacao de cada uma. Retorna (output, filename)."""
    audit_validacao = _obter_validacao_do_usuario(execucao_id, usuario)
    detalhes = audit_validacao.detalhes_json or {}
    autorizado = detalhes.get("decisao") == DECISAO_CADASTRAR

    registros = []
    problemas_por_linha = []
    for item in audit_validacao.items.order_by("linha_numero", "id"):
        com_problema = item.status in {LINHA_ERRO, LINHA_JA_EXISTE}
        problemas_por_linha.append(_colunas_com_problema(item.mensagem) if com_problema else {})
        motivo = item.mensagem or ""
        if item.status == LINHA_PRONTA:
            motivo = (
                "Ainda nao enviado ao IXC: o cadastro esta em andamento ou foi interrompido antes desta linha."
                if autorizado else "Sem erros. Nao foi criado porque o cadastro nao foi autorizado."
            )
        dados = item.dados_json or {}
        registros.append(
            {
                COLUNA_STATUS: STATUS_PLANILHA[item.status],
                COLUNA_MOTIVO: motivo,
                COLUNA_ID_IXC: dados.get(COLUNA_ID_IXC) or "",
                **{coluna: dados.get(coluna) for coluna in detalhes["colunas"]},
            }
        )
    # Coluna obrigatoria que nem existe no arquivo enviado entra no fim, para o usuario preencher.
    colunas_ausentes = sorted({c for p in problemas_por_linha for c in p} - set(detalhes["colunas"]))
    # dtype=object: sem isso uma celula vazia transforma os numeros da coluna em decimais.
    df = pd.DataFrame(
        registros,
        columns=[COLUNA_STATUS, COLUNA_MOTIVO, COLUNA_ID_IXC, *detalhes["colunas"], *colunas_ausentes],
        dtype=object,
    )

    output = BytesIO()
    with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
        df.to_excel(writer, index=False, sheet_name="Resultado_Cadastro_Clientes")
        workbook = writer.book
        worksheet = writer.sheets["Resultado_Cadastro_Clientes"]
        for coluna_numero, coluna in enumerate(df.columns):
            largura = {COLUNA_STATUS: 28, COLUNA_MOTIVO: 80, COLUNA_ID_IXC: 12}.get(coluna, 22)
            if coluna in {"Razao_Social", "Nome_Fantasia", "Endereco", "Observacao"}:
                largura = 36
            worksheet.set_column(coluna_numero, coluna_numero, largura)
        for status, (fundo, fonte) in CORES_STATUS_PLANILHA.items():
            formato = workbook.add_format({"bg_color": fundo, "font_color": fonte, "bold": True})
            worksheet.conditional_format(
                1, 0, max(len(df), 1), 0,
                {"type": "cell", "criteria": "==", "value": f'"{STATUS_PLANILHA[status]}"', "format": formato},
            )
        _destacar_celulas_com_problema(workbook, worksheet, df, problemas_por_linha)
        worksheet.freeze_panes(1, 1)
        worksheet.autofilter(0, 0, max(len(df), 1), len(df.columns) - 1)
        escrever_aba_ajuda(
            workbook, detalhes.get("opcoes_tipo_cliente") or [], detalhes.get("opcoes_filial") or [],
            com_orientacoes=True,
        )

    output.seek(0)
    if autorizado:
        return output, "Resultado_Cadastro_Clientes_IXC.xlsx"
    return output, "Validacao_Clientes_IXC_NAO_CADASTRADOS.xlsx"


def obter_progresso_cadastro_clientes_ixc(execucao_id):
    """Estado de uma execucao do cadastro de clientes IXC para a tela (polling).

    status: nao_encontrado (upload ainda chegando), em_andamento (fase leitura/carregando/
    preparando/validacao/envio, com linha e contadores), aguardando_decisao (validada, nada
    criado ainda), nao_cadastrado (usuario nao autorizou), concluido (cadastro enviado ao IXC)
    ou recusado_limite (acima do limite de clientes).
    """
    if not execucao_id:
        return {"status": "nao_encontrado"}

    audits = {
        audit.action: audit
        for audit in IntegrationAudit.objects.filter(
            integration=CADASTRO_CLIENTE_IXC_INTEGRATION, execucao_id=execucao_id
        ).order_by("id")
    }
    if "execucao_integracao" in audits:
        audit = audits["execucao_integracao"]
        return {
            "status": "concluido",
            "total": audit.total_registros,
            "ok": audit.total_sucessos,
            "erros": audit.total_erros,
        }
    if "planilha_recusada_limite" in audits:
        return {
            "status": "recusado_limite",
            "mensagem": (audits["planilha_recusada_limite"].detalhes_json or {}).get("motivo", ""),
        }
    if ACAO_VALIDACAO in audits:
        audit = audits[ACAO_VALIDACAO]
        decisao = (audit.detalhes_json or {}).get("decisao")
        if decisao != DECISAO_CADASTRAR:
            status = "nao_cadastrado" if decisao else "aguardando_decisao"
            return {"status": status, **_contar_linhas_validacao(audit)}
    if "importacao_planilha" in audits:
        return {"status": "em_andamento", **(audits["importacao_planilha"].progresso_atual or {})}
    return {"status": "nao_encontrado"}
