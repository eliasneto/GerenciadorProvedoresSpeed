from io import BytesIO
import logging
from urllib.parse import urlencode

import pandas as pd
from django.contrib import messages
from django.contrib.auth import get_user_model
from django.contrib.auth.decorators import login_required, user_passes_test
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db.models import Sum
from django.http import HttpResponse, JsonResponse
from django.shortcuts import redirect, render
from django.views.decorators.http import require_GET, require_POST

from apps.core.integration_audit import registrar_auditoria_integracao
from apps.backoffice.ajuda_cadastro_cliente_ixc import escrever_aba_ajuda
from apps.backoffice.services import (
    CADASTRO_CLIENTE_IXC_INTEGRATION,
    DECISAO_CADASTRAR,
    DECISAO_NAO_CADASTRAR,
    DecisaoCadastroClienteError,
    PlanilhaCadastroClienteForaDoLimiteError,
    buscar_opcoes_ixc,
    cadastrar_clientes_validados_ixc,
    gerar_planilha_resultado_cadastro_clientes_ixc,
    obter_progresso_cadastro_clientes_ixc,
    processar_atendimento_import,
    processar_cotacao_import,
    registrar_decisao_cadastro_clientes_ixc,
    validar_planilha_cadastro_clientes_ixc,
)
from apps.core.models import AutomacaoMenu, IntegrationAudit
from apps.core.automacoes_registry import automacoes_do_menu, permissao_automacao, redirect_kwargs_pagina_automacao
from apps.integracoes.ixc.services.cria_atendimento_ixc import TIPOS_PROCESSO

logger = logging.getLogger(__name__)

XLSX_CONTENT_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

ATENDIMENTO_COLUNAS = [
    "Cliente_ID",
    "Login_ID",
    "Contrato_ID",
    "Filial_ID",
    "Assunto_ID",
    "Departamento_ID",
    "Tipo_Processo",
    "Workflow_ID",
    "Assunto_Descricao",
    "Descricao",
]

ATENDIMENTO_COLUNAS_ID = [
    "Cliente_ID",
    "Login_ID",
    "Contrato_ID",
    "Filial_ID",
    "Assunto_ID",
    "Departamento_ID",
    "Workflow_ID",
]

ATENDIMENTO_COLUNAS_LISTA = {
    "Tipo_Processo": TIPOS_PROCESSO,
}


def grupo_backoffice_required(user):
    if not user.is_authenticated:
        return False
    if user.groups.filter(name="Backoffice").exists() or user.is_superuser:
        return True
    raise PermissionDenied


def aplicar_validacao_campos_id(workbook, worksheet, colunas, campos_id, campos_lista=None):
    header_format = workbook.add_format({"bold": True, "bg_color": "#D7E4BC", "border": 1})
    inteiro_format = workbook.add_format({"num_format": "0"})
    campos_lista = campos_lista or {}

    for col_num, value in enumerate(colunas):
        worksheet.write(0, col_num, value, header_format)
        worksheet.set_column(col_num, col_num, 24, inteiro_format if value in campos_id else None)

        if value in campos_id:
            worksheet.data_validation(
                1, col_num, 5000, col_num,
                {
                    "validate": "integer",
                    "criteria": ">=",
                    "value": 0,
                    "ignore_blank": True,
                    "input_title": f"{value} numerico",
                    "input_message": "Informe apenas o ID numerico do IXC.",
                    "error_title": "Valor invalido",
                    "error_message": f"O campo {value} aceita somente numeros inteiros.",
                },
            )
        elif value in campos_lista:
            opcoes = campos_lista[value]
            worksheet.data_validation(
                1, col_num, 5000, col_num,
                {
                    "validate": "list",
                    "source": opcoes,
                    "ignore_blank": False,
                    "input_title": f"Selecione o {value}",
                    "input_message": f"Opcoes: {', '.join(opcoes)}",
                    "error_title": "Valor invalido",
                    "error_message": f"O campo {value} aceita apenas: {', '.join(opcoes)}.",
                },
            )


def _redirect_pagina_automacao(slug):
    url_name, kwargs = redirect_kwargs_pagina_automacao(slug)
    return redirect(url_name, **kwargs)


DASHBOARD_AUTOMACOES = [
    {"integration": "logins_ixc", "label": "Logins IXC", "icone": "database"},
    {"integration": "atendimento_ixc", "label": "Atendimento IXC", "icone": "headphones"},
    {"integration": CADASTRO_CLIENTE_IXC_INTEGRATION, "label": "Clientes IXC", "icone": "user-round-plus"},
]


@user_passes_test(grupo_backoffice_required)
@login_required
def dashboard(request):
    User = get_user_model()
    integracoes_nomes = [item["integration"] for item in DASHBOARD_AUTOMACOES]

    usuario_filtro = (request.GET.get("usuario") or "").strip()
    integracao_filtro = (request.GET.get("integracao") or "").strip()
    mes_filtro = (request.GET.get("mes") or "").strip()  # formato YYYY-MM (input type="month")

    base_queryset = IntegrationAudit.objects.filter(
        integration__in=integracoes_nomes,
        action="execucao_integracao",
    )

    if usuario_filtro:
        base_queryset = base_queryset.filter(usuario_id=usuario_filtro)

    if integracao_filtro in integracoes_nomes:
        base_queryset = base_queryset.filter(integration=integracao_filtro)

    if mes_filtro:
        try:
            ano_str, mes_str = mes_filtro.split("-")
            base_queryset = base_queryset.filter(criado_em__year=int(ano_str), criado_em__month=int(mes_str))
        except (ValueError, AttributeError):
            mes_filtro = ""

    cards = []
    for item in DASHBOARD_AUTOMACOES:
        execucoes = base_queryset.filter(integration=item["integration"])
        agregados = execucoes.aggregate(total_sucessos=Sum("total_sucessos"))
        cards.append({
            **item,
            "total_execucoes": execucoes.count(),
            "total_sucessos": agregados["total_sucessos"] or 0,
            "ultima_execucao": execucoes.order_by("-criado_em").first(),
        })

    labels_por_integracao = {item["integration"]: item["label"] for item in DASHBOARD_AUTOMACOES}

    paginator = Paginator(base_queryset.select_related("usuario").order_by("-criado_em"), 20)
    page_number = request.GET.get("page")
    page_obj = paginator.get_page(page_number)
    for registro in page_obj:
        registro.label = labels_por_integracao.get(registro.integration, registro.integration)
        registro.usuario_nome = (
            (registro.usuario.get_full_name() or registro.usuario.username)
            if registro.usuario else "-"
        )

    usuarios_disponiveis = User.objects.filter(is_active=True).order_by("first_name", "last_name", "username")

    filtros_query = urlencode({
        k: v for k, v in {
            "usuario": usuario_filtro,
            "integracao": integracao_filtro,
            "mes": mes_filtro,
        }.items() if v
    })

    return render(request, "backoffice/dashboard.html", {
        "cards": cards,
        "page_obj": page_obj,
        "usuarios_disponiveis": usuarios_disponiveis,
        "automacoes_disponiveis": DASHBOARD_AUTOMACOES,
        "usuario_filtro": usuario_filtro,
        "integracao_filtro": integracao_filtro,
        "mes_filtro": mes_filtro,
        "filtros_query": filtros_query,
    })


@user_passes_test(permissao_automacao("cotacao_import"))
@login_required
def cotacao_import(request):
    if request.method == "POST" and request.FILES.get("arquivo_cotacao"):
        arquivo = request.FILES["arquivo_cotacao"]

        try:
            output, filename, sucessos, falhas = processar_cotacao_import(arquivo, request.user)

            messages.info(
                request,
                f"Processamento concluido! {sucessos} Sucessos | {falhas} Erros. O relatorio foi transferido automaticamente.",
            )

            response = HttpResponse(output.getvalue(), content_type=XLSX_CONTENT_TYPE)
            response["Content-Disposition"] = f"attachment; filename={filename}"
            return response

        except Exception as e:
            logger.exception("Erro ao processar ficheiro de cotacao.")
            messages.error(request, f"Erro ao processar ficheiro: {str(e)}")
            return _redirect_pagina_automacao("cotacao_import")

    return render(request, "backoffice/cotacao_import.html", {
        "automacoes": automacoes_do_menu(AutomacaoMenu.MENU_BACKOFFICE),
    })


@user_passes_test(permissao_automacao("cotacao_import"))
@login_required
def download_modelo_cotacao(request):
    if request.method != "POST":
        return _redirect_pagina_automacao("cotacao_import")
    colunas = [
        "Cliente_ID",
        "Login_Contrato_ID",
        "Plano_ID",
        "Login_Login",
        "Login_Senha_Cliente",
        "End_CEP",
        "End_Bairro",
        "End_Cidade_ID_IXC",
        "End_Logradouro",
        "End_Numero",
        "End_Referencia",
        "Obs_Cliente",
        "VELOCIDADE",
        "TIPO DE ACESSO",
        "BLOCO IP",
        "DUPLA ABORDAGEM",
        "ENTREGA RB",
    ]

    instrucoes = {
        "Campo": colunas,
        "O que colocar?": [
            "ID do Cliente no IXC (Ex: 55)",
            "ID do Contrato do Cliente (Ex: 1151)",
            "ID do Plano de Velocidade (Ex: 4)",
            "O nome de utilizador PPPoE (Ex: joao_silva)",
            "A palavra-passe do login (Ex: 123456)",
            "CEP sem traco (Ex: 60346165)",
            "Nome do Bairro",
            "ID numerico da Cidade no IXC (Ex: 948). Nao usar nome da cidade.",
            "Rua/Avenida",
            "Numero da residencia",
            "Ponto de referencia",
            "Alguma observacao importante",
            "Velocidade contratada do endereco (Ex: 500 Mbps)",
            "Tipo de acesso do endereco (Ex: Fibra, Radio, MPLS)",
            "Bloco de IP do endereco (Ex: /30, /29, IPv4 bloco/30)",
            "Opcional: Sim ou Nao",
            "Opcional: Sim ou Nao",
        ],
        "Obrigatorio?": [
            "Sim",
            "Sim",
            "Sim",
            "Sim",
            "Sim",
            "Sim",
            "Sim",
            "Sim",
            "Sim",
            "Sim",
            "Nao",
            "Nao",
            "Nao",
            "Nao",
            "Nao",
            "Nao",
            "Nao",
        ],
    }

    df_modelo = pd.DataFrame(columns=colunas)
    df_ajuda = pd.DataFrame(instrucoes)

    output = BytesIO()

    with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
        df_modelo.to_excel(writer, index=False, sheet_name="Preencher_Aqui")
        df_ajuda.to_excel(writer, index=False, sheet_name="Instrucoes_Ajuda")

        workbook = writer.book
        worksheet_modelo = writer.sheets["Preencher_Aqui"]
        header_format = workbook.add_format(
            {"bold": True, "bg_color": "#D7E4BC", "border": 1}
        )

        for col_num, value in enumerate(df_modelo.columns.values):
            worksheet_modelo.write(0, col_num, value, header_format)
            worksheet_modelo.set_column(col_num, col_num, 24)

    output.seek(0)
    registrar_auditoria_integracao(
        integration="logins_ixc",
        action="download_modelo",
        usuario=request.user,
        arquivo_nome="modelo_importacao_ixc.xlsx",
        detalhes={"colunas": colunas},
    )
    response = HttpResponse(
        output.read(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = "attachment; filename=modelo_importacao_ixc.xlsx"
    return response


@user_passes_test(permissao_automacao("atendimento_import"))
@login_required
def download_modelo_atendimento(request):
    if request.method != "POST":
        return _redirect_pagina_automacao("atendimento_import")
    campos_obrigatorios = set(ATENDIMENTO_COLUNAS) - {"Workflow_ID"}

    instrucoes_campos = [
        {
            "Campo": "Cliente_ID",
            "Descricao": "ID numerico do cliente no IXC.",
            "Tipo de dado": "Numero inteiro",
            "Obrigatorio?": "Sim",
            "Regras / Exemplo": "Use apenas o ID numerico. Ex.: 1234",
        },
        {
            "Campo": "Login_ID",
            "Descricao": "ID numerico do login do cliente no IXC.",
            "Tipo de dado": "Numero inteiro",
            "Obrigatorio?": "Sim",
            "Regras / Exemplo": "Nao usar nome, endereco ou texto. Ex.: 5678",
        },
        {
            "Campo": "Contrato_ID",
            "Descricao": "ID numerico do contrato no IXC.",
            "Tipo de dado": "Numero inteiro",
            "Obrigatorio?": "Sim",
            "Regras / Exemplo": "Use apenas o ID numerico do contrato no IXC.",
        },
        {
            "Campo": "Filial_ID",
            "Descricao": "ID numerico da filial do IXC responsavel pelo atendimento.",
            "Tipo de dado": "Numero inteiro",
            "Obrigatorio?": "Sim",
            "Regras / Exemplo": "Use apenas o ID numerico. Ex.: 1",
        },
        {
            "Campo": "Assunto_ID",
            "Descricao": "ID numerico do assunto do ticket cadastrado no IXC.",
            "Tipo de dado": "Numero inteiro",
            "Obrigatorio?": "Sim",
            "Regras / Exemplo": "Consulte no IXC em Suporte > Assuntos. Use apenas o ID numerico.",
        },
        {
            "Campo": "Departamento_ID",
            "Descricao": "ID numerico do departamento/setor do IXC que vai receber o atendimento.",
            "Tipo de dado": "Numero inteiro",
            "Obrigatorio?": "Sim",
            "Regras / Exemplo": "Consulte no IXC em Suporte > Departamentos. Use apenas o ID numerico.",
        },
        {
            "Campo": "Tipo_Processo",
            "Descricao": "Define o tipo de processo que sera aberto no IXC. Controla se o workflow sera acionado ou nao.",
            "Tipo de dado": "Lista (Avulso / Cotacao Parceiro / Outro)",
            "Obrigatorio?": "Sim",
            "Regras / Exemplo": (
                "Avulso = sem workflow, nenhuma OS gerada automaticamente. "
                "Cotacao Parceiro = workflow 18, gera OS de instalacao automaticamente. "
                "Outro = usa o workflow informado em Workflow_ID."
            ),
        },
        {
            "Campo": "Workflow_ID",
            "Descricao": "ID numerico do workflow do IXC acionado ao abrir o atendimento.",
            "Tipo de dado": "Numero inteiro",
            "Obrigatorio?": "Condicional (depende do Tipo_Processo)",
            "Regras / Exemplo": (
                "Avulso: deixe VAZIO. "
                "Cotacao Parceiro: informe exatamente 18. "
                "Outro: informe o ID do workflow desejado. "
                "Qualquer divergencia bloqueia o envio de toda a planilha."
            ),
        },
        {
            "Campo": "Assunto_Descricao",
            "Descricao": "Titulo do atendimento exibido no IXC.",
            "Tipo de dado": "Texto",
            "Obrigatorio?": "Sim",
            "Regras / Exemplo": "Titulo que aparece no atendimento dentro do IXC.",
        },
        {
            "Campo": "Descricao",
            "Descricao": "Texto da primeira mensagem do atendimento no IXC.",
            "Tipo de dado": "Texto",
            "Obrigatorio?": "Sim",
            "Regras / Exemplo": (
                "Descreva o motivo do atendimento. "
                "O sistema acrescenta automaticamente o nome e horario do usuario que realizou a importacao."
            ),
        },
    ]

    regras_tipo_processo = [
        {
            "Tipo_Processo": "Avulso",
            "Workflow_ID": "Vazio (deixar em branco)",
            "Resultado": "VALIDO",
            "O que acontece no IXC": "Cria o atendimento sem acionar nenhum workflow. Nenhuma OS e gerada automaticamente.",
        },
        {
            "Tipo_Processo": "Avulso",
            "Workflow_ID": "Qualquer numero preenchido",
            "Resultado": "ERRO",
            "O que acontece no IXC": "Bloqueado antes de enviar. Avulso nao aceita Workflow_ID. Remova o valor ou mude o Tipo_Processo.",
        },
        {
            "Tipo_Processo": "Cotacao Parceiro",
            "Workflow_ID": "18",
            "Resultado": "VALIDO",
            "O que acontece no IXC": "Aciona o workflow 18 do IXC, que gera a OS de instalacao automaticamente.",
        },
        {
            "Tipo_Processo": "Cotacao Parceiro",
            "Workflow_ID": "Vazio ou diferente de 18",
            "Resultado": "ERRO",
            "O que acontece no IXC": "Bloqueado antes de enviar. Cotacao Parceiro exige exatamente Workflow_ID = 18.",
        },
        {
            "Tipo_Processo": "Outro",
            "Workflow_ID": "Qualquer numero preenchido",
            "Resultado": "VALIDO",
            "O que acontece no IXC": "Aciona o workflow informado no IXC. Verifique o ID correto antes de importar.",
        },
        {
            "Tipo_Processo": "Outro",
            "Workflow_ID": "Vazio",
            "Resultado": "ERRO",
            "O que acontece no IXC": "Bloqueado antes de enviar. Outro exige Workflow_ID preenchido.",
        },
    ]

    df_instrucoes = pd.DataFrame(instrucoes_campos)
    df_modelo = pd.DataFrame(columns=ATENDIMENTO_COLUNAS)

    output = BytesIO()
    with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
        df_modelo.to_excel(writer, index=False, sheet_name="Modelo_OS")
        df_instrucoes.to_excel(writer, index=False, sheet_name="Instrucoes_Ajuda")

        workbook = writer.book
        worksheet_modelo = writer.sheets["Modelo_OS"]
        worksheet_ajuda = writer.sheets["Instrucoes_Ajuda"]

        aplicar_validacao_campos_id(
            workbook,
            worksheet_modelo,
            ATENDIMENTO_COLUNAS,
            ATENDIMENTO_COLUNAS_ID,
            campos_lista=ATENDIMENTO_COLUNAS_LISTA,
        )

        header_format = workbook.add_format({"bold": True, "bg_color": "#D7E4BC", "border": 1})
        header_obrig_format = workbook.add_format({"bold": True, "bg_color": "#D7E4BC", "border": 1})
        header_text_format = workbook.add_format({"bold": True})
        required_star_format = workbook.add_format({"bold": True, "font_color": "#DC2626"})

        for col_num, col_name in enumerate(ATENDIMENTO_COLUNAS):
            largura = 28 if col_name in {"Assunto_Descricao", "Descricao"} else 20
            if col_name in campos_obrigatorios:
                worksheet_modelo.write_rich_string(
                    0, col_num,
                    header_text_format, col_name,
                    required_star_format, "*",
                    header_obrig_format,
                )
            else:
                worksheet_modelo.write(0, col_num, col_name, header_format)
            worksheet_modelo.set_column(col_num, col_num, largura)

        larguras_ajuda = [20, 42, 26, 22, 60]
        for col_num, largura in enumerate(larguras_ajuda):
            worksheet_ajuda.set_column(col_num, col_num, largura)

        titulo_format = workbook.add_format({
            "bold": True, "bg_color": "#1E3A5F", "font_color": "#FFFFFF", "border": 1,
        })
        secao_header_format = workbook.add_format({
            "bold": True, "bg_color": "#D7E4BC", "border": 1,
        })
        secao_cell_format = workbook.add_format({"border": 1, "text_wrap": True})
        valido_format = workbook.add_format({
            "border": 1, "bg_color": "#D9EAD3", "bold": True, "text_wrap": True,
        })
        erro_format = workbook.add_format({
            "border": 1, "bg_color": "#F4CCCC", "bold": True, "text_wrap": True,
        })
        aviso_format = workbook.add_format({
            "bold": True, "bg_color": "#FCE5CD", "border": 1, "text_wrap": True,
        })

        linha_ref = len(instrucoes_campos) + 2

        worksheet_ajuda.merge_range(
            linha_ref, 0, linha_ref, 4,
            "Regras de validacao: Tipo_Processo x Workflow_ID",
            titulo_format,
        )
        linha_ref += 1

        cabecalhos_regras = ["Tipo_Processo", "Workflow_ID", "Resultado", "O que acontece no IXC"]
        for col_num, cab in enumerate(cabecalhos_regras):
            worksheet_ajuda.write(linha_ref, col_num, cab, secao_header_format)
        linha_ref += 1

        for regra in regras_tipo_processo:
            resultado = regra["Resultado"]
            fmt_resultado = valido_format if resultado == "VALIDO" else erro_format
            worksheet_ajuda.write(linha_ref, 0, regra["Tipo_Processo"], secao_cell_format)
            worksheet_ajuda.write(linha_ref, 1, regra["Workflow_ID"], secao_cell_format)
            worksheet_ajuda.write(linha_ref, 2, resultado, fmt_resultado)
            worksheet_ajuda.write(linha_ref, 3, regra["O que acontece no IXC"], secao_cell_format)
            worksheet_ajuda.set_row(linha_ref, 36)
            linha_ref += 1

        linha_ref += 1
        worksheet_ajuda.merge_range(
            linha_ref, 0, linha_ref, 4,
            "ATENCAO: Validacao 'tudo ou nada'",
            titulo_format,
        )
        linha_ref += 1
        worksheet_ajuda.merge_range(
            linha_ref, 0, linha_ref, 4,
            (
                "Se qualquer linha da planilha tiver divergencia entre Tipo_Processo e Workflow_ID, "
                "NENHUM registro e enviado ao IXC. O sistema retorna a planilha com os erros identificados "
                "em cada linha. Corrija todos antes de reimportar."
            ),
            aviso_format,
        )
        worksheet_ajuda.set_row(linha_ref, 48)

    output.seek(0)
    registrar_auditoria_integracao(
        integration="atendimento_ixc",
        action="download_modelo",
        usuario=request.user,
        arquivo_nome="Modelo_Importacao_OS_IXC.xlsx",
        detalhes={"colunas": ATENDIMENTO_COLUNAS, "campos_id_numericos": ATENDIMENTO_COLUNAS_ID},
    )
    response = HttpResponse(
        output.read(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = "attachment; filename=Modelo_Importacao_OS_IXC.xlsx"
    return response


@user_passes_test(permissao_automacao("atendimento_import"))
@login_required
def atendimento_import(request):
    if request.method == "POST" and request.FILES.get("arquivo_atendimento"):
        arquivo = request.FILES["arquivo_atendimento"]

        try:
            output, filename = processar_atendimento_import(arquivo, request.user)
            response = HttpResponse(output.getvalue(), content_type=XLSX_CONTENT_TYPE)
            response["Content-Disposition"] = f"attachment; filename={filename}"
            return response

        except Exception:
            logger.exception("Falha ao gerar o relatorio de O.S. IXC.")
            return HttpResponse(status=400)

    return _redirect_pagina_automacao("atendimento_import")


@user_passes_test(permissao_automacao("cadastrar_clientes_ixc"))
@login_required
def cadastrar_clientes_ixc(request):
    if request.method != "POST":
        return _redirect_pagina_automacao("cadastrar_clientes_ixc")

    arquivo = request.FILES.get("arquivo_cadastro_cliente_ixc")
    if not arquivo:
        messages.error(request, "Selecione uma planilha para processar o cadastro de clientes no IXC.")
        return _redirect_pagina_automacao("cadastrar_clientes_ixc")

    execucao_id = _execucao_id(request.POST)
    if not execucao_id:
        return JsonResponse({"erro": "Atualize a pagina e envie a planilha novamente."}, status=400)

    try:
        contadores = validar_planilha_cadastro_clientes_ixc(arquivo, request.user, execucao_id)
    except (PlanilhaCadastroClienteForaDoLimiteError, DecisaoCadastroClienteError) as exc:
        return JsonResponse({"erro": str(exc)}, status=400)
    except Exception:
        logger.exception("Falha ao validar a planilha de clientes do IXC.")
        return JsonResponse(
            {"erro": "Falha ao validar a planilha. Nada foi cadastrado no IXC. Confira o arquivo e tente de novo."},
            status=500,
        )
    return JsonResponse({"status": "aguardando_decisao", **contadores})


def _execucao_id(dados):
    return (dados.get("execucao_id") or "").strip()[:64]


def _resposta_planilha_resultado(execucao_id, usuario):
    output, filename = gerar_planilha_resultado_cadastro_clientes_ixc(execucao_id, usuario)
    response = HttpResponse(output.getvalue(), content_type=XLSX_CONTENT_TYPE)
    response["Content-Disposition"] = f"attachment; filename={filename}"
    return response


@user_passes_test(permissao_automacao("cadastrar_clientes_ixc"))
@login_required
@require_POST
def decidir_cadastro_clientes_ixc(request):
    """Resposta do usuario apos a validacao: cadastrar as linhas prontas ou so baixar a planilha."""
    execucao_id = _execucao_id(request.POST)
    decisao = request.POST.get("decisao")
    try:
        if decisao == DECISAO_CADASTRAR:
            cadastrar_clientes_validados_ixc(execucao_id, request.user)
        elif decisao == DECISAO_NAO_CADASTRAR:
            registrar_decisao_cadastro_clientes_ixc(execucao_id, request.user, decisao)
        else:
            return JsonResponse({"erro": "Decisao invalida."}, status=400)
        return _resposta_planilha_resultado(execucao_id, request.user)
    except DecisaoCadastroClienteError as exc:
        return JsonResponse({"erro": str(exc)}, status=409)
    except Exception:
        logger.exception("Falha ao concluir o cadastro de clientes no IXC.")
        return JsonResponse(
            {"erro": "O processamento foi interrompido. Baixe a planilha de resultado para ver o que ja foi cadastrado."},
            status=500,
        )


@user_passes_test(permissao_automacao("cadastrar_clientes_ixc"))
@login_required
@require_GET
def baixar_resultado_cadastro_clientes_ixc(request):
    try:
        return _resposta_planilha_resultado(_execucao_id(request.GET), request.user)
    except DecisaoCadastroClienteError as exc:
        messages.error(request, str(exc))
        return _redirect_pagina_automacao("cadastrar_clientes_ixc")


@user_passes_test(permissao_automacao("cadastrar_clientes_ixc"))
@login_required
def progresso_cadastro_clientes_ixc(request):
    execucao_id = (request.GET.get("execucao_id") or "").strip()[:64]
    return JsonResponse(obter_progresso_cadastro_clientes_ixc(execucao_id))


@user_passes_test(permissao_automacao("cadastrar_clientes_ixc"))
@login_required
def download_template_cadastro_cliente_ixc(request):
    opcoes_tipo_cliente = buscar_opcoes_ixc("tipo_cliente", campo_nome="tipo_cliente")
    opcoes_filial = buscar_opcoes_ixc("filial")

    colunas = [
        "Razao_Social",
        "CNPJ_CPF",
        "Nome_Fantasia",
        "Tipo_Pessoa",
        "IE_RG",
        "Contribuinte_ICMS",
        "Tipo_Cliente_Fiscal",
        "Tipo_Localidade",
        "CEP",
        "Endereco",
        "Numero",
        "Bairro",
        "Cidade_ID_IXC",
        "Complemento",
        "Referencia",
        "Contato_Nome",
        "Email",
        "Telefone",
        "Tipo_Cliente_ID",
        "Tipo_Assinante_ID",
        "Filial_ID",
        "Vendedor_ID",
        "Observacao",
        "Ativo",
        "Permitir_Duplicidade",
        "Prospeccao",
        "Confirmar_Cadastro",
    ]
    campos_obrigatorios_planilha = {
        "Razao_Social",
        "CNPJ_CPF",
        "CEP",
        "Endereco",
        "Bairro",
        "Cidade_ID_IXC",
        "Email",
        "Telefone",
        "Tipo_Cliente_ID",
        "Tipo_Assinante_ID",
        "Filial_ID",
        "Confirmar_Cadastro",
    }
    output = BytesIO()
    with pd.ExcelWriter(output, engine="xlsxwriter") as writer:
        df_modelo = pd.DataFrame(
            [
                {
                    "Razao_Social": "Teste de Cadastro de clinete",
                    "CNPJ_CPF": "123.456.789-09",
                    "Nome_Fantasia": "Teste de Cadastro de clinete",
                    "Tipo_Pessoa": "F",
                    "IE_RG": "",
                    "Contribuinte_ICMS": "N",
                    "Tipo_Cliente_Fiscal": "99",
                    "Tipo_Localidade": "U",
                    "CEP": "60863-012",
                    "Endereco": "Rua Canario",
                    "Numero": "SN",
                    "Bairro": "Messejana",
                    "Cidade_ID_IXC": "948",
                    "Complemento": "",
                    "Referencia": "",
                    "Contato_Nome": "",
                    "Email": "teste.cadastro@exemplo.com.br",
                    "Telefone": "(00) 00000-0000",
                    "Tipo_Cliente_ID": "8",
                    "Tipo_Assinante_ID": "3",
                    "Filial_ID": "1",
                    "Vendedor_ID": "",
                    "Observacao": "Cliente criado via teste de cadastro em massa pela API.",
                    "Ativo": "S",
                    "Permitir_Duplicidade": "Nao",
                    "Prospeccao": "Nao",
                    "Confirmar_Cadastro": "SIM",
                }
            ],
            columns=colunas,
        )
        df_modelo.to_excel(writer, index=False, sheet_name="Modelo_Cadastro_Cliente_IXC")

        workbook = writer.book
        worksheet = writer.sheets["Modelo_Cadastro_Cliente_IXC"]
        header_format = workbook.add_format({"bg_color": "#DCFCE7", "border": 1})
        header_plain_format = workbook.add_format({"bold": True, "bg_color": "#DCFCE7", "border": 1})
        header_text_format = workbook.add_format({"bold": True})
        required_star_format = workbook.add_format({"bold": True, "font_color": "#DC2626"})
        integer_format = workbook.add_format({"num_format": "0"})

        for col_num, value in enumerate(colunas):
            if value in campos_obrigatorios_planilha:
                worksheet.write_rich_string(0, col_num, header_text_format, value, required_star_format, "*", header_format)
            else:
                worksheet.write(0, col_num, value, header_plain_format)
            largura = 22
            if value in {"Razao_Social", "Nome_Fantasia", "Endereco", "Observacao"}:
                largura = 36
            if value in {"Complemento", "Referencia", "Contato_Nome", "Email"}:
                largura = 28
            formato = integer_format if value in {"Cidade_ID_IXC", "Tipo_Cliente_ID", "Tipo_Assinante_ID", "Filial_ID", "Vendedor_ID"} else None
            worksheet.set_column(col_num, col_num, largura, formato)

        escrever_aba_ajuda(workbook, opcoes_tipo_cliente, opcoes_filial)

        worksheet.data_validation(1, 6, 5000, 6, {"validate": "list", "source": ["01", "02", "03", "04", "05", "99"], "ignore_blank": True, "input_title": "Tipo_Cliente_Fiscal", "input_message": "01=Comercial 02=Industrial 03=Servicos 04=Prod.Rural 05=Simples 99=Outros"})
        worksheet.data_validation(1, 7, 5000, 7, {"validate": "list", "source": ["U", "R"], "ignore_blank": True, "input_title": "Tipo_Localidade", "input_message": "Use U para Urbano ou R para Rural.", "error_title": "Valor invalido", "error_message": "Tipo_Localidade deve ser U (Urbano) ou R (Rural)."})
        worksheet.data_validation(1, 23, 5000, 23, {"validate": "list", "source": ["S", "N"], "ignore_blank": True, "input_title": "Ativo", "input_message": "Deixe S para ativo ou N para inativo."})
        worksheet.data_validation(1, 24, 5000, 24, {"validate": "list", "source": ["Sim", "Nao"], "ignore_blank": True, "input_title": "Permitir_Duplicidade", "input_message": "Sim para cadastrar mesmo que o CNPJ/CPF ja exista no IXC. Nao ou vazio para bloquear duplicatas."})
        worksheet.data_validation(1, 25, 5000, 25, {"validate": "list", "source": ["Sim", "Nao"], "ignore_blank": True, "input_title": "Prospeccao", "input_message": "Sim para marcar como prospeccao no CRM do IXC, Nao para nao marcar."})
        worksheet.data_validation(1, 26, 5000, 26, {"validate": "list", "source": ["SIM"], "ignore_blank": False, "input_title": "Confirmacao obrigatoria", "input_message": "Digite SIM para autorizar o cadastro do cliente.", "error_title": "Confirmacao obrigatoria", "error_message": "Para cadastrar, o campo Confirmar_Cadastro deve conter SIM."})

    registrar_auditoria_integracao(
        integration=CADASTRO_CLIENTE_IXC_INTEGRATION,
        action="download_modelo",
        usuario=request.user,
        arquivo_nome="Modelo_Cadastro_Clientes_IXC.xlsx",
        detalhes={"colunas": colunas},
    )

    response = HttpResponse(
        output.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = "attachment; filename=Modelo_Cadastro_Clientes_IXC.xlsx"
    return response
