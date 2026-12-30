"""Aba Instrucoes_Ajuda do Cadastro de Clientes IXC, usada na planilha modelo e na de resultado."""

ABA_AJUDA = "Instrucoes_Ajuda"

ORIENTACOES_CORRECAO = [
    ("1. Onde corrigir", "Na primeira aba, corrija as celulas em vermelho. Vermelha sem texto = campo obrigatorio vazio."),
    ("2. O que ha de errado", "A coluna Motivo explica o problema de cada linha."),
    ("3. Como reenviar", "Salve e envie esta mesma planilha. Nao apague as linhas CADASTRADO: elas sao ignoradas."),
    ("CADASTRADO", "Cliente criado no IXC, com o ID na coluna ID_IXC. Nao precisa fazer nada."),
    ("ERRO: CORRIGIR", "Cliente nao criado. Corrija as celulas em vermelho e envie de novo."),
    ("JÁ EXISTE NO IXC", "Cliente nao criado: ja ha outro com o mesmo CNPJ/CPF ou razao social (campo em amarelo). Confira pelo ID_IXC."),
    ("PRONTO: NÃO CADASTRADO", "Linha sem erro que ainda nao foi criada. Envie a planilha e confirme o cadastro."),
]


def _instrucoes_campos(opcoes_tipo_cliente, opcoes_filial):
    return [
        {"Campo": "Razao_Social", "Descricao": "Nome ou razao social que sera cadastrado no cliente do IXC.", "Tipo de dado": "Texto", "Obrigatorio?": "Sim", "Regras / Exemplo": "Ex.: CLIENTE TESTE LTDA"},
        {"Campo": "CNPJ_CPF", "Descricao": "Documento principal do cliente. O sistema usa para evitar duplicidade.", "Tipo de dado": "Texto numerico", "Obrigatorio?": "Sim", "Regras / Exemplo": "Aceita CPF ou CNPJ, com ou sem mascara. Ex.: 12345678000199"},
        {"Campo": "Nome_Fantasia", "Descricao": "Nome fantasia do cliente no IXC.", "Tipo de dado": "Texto", "Obrigatorio?": "Nao", "Regras / Exemplo": "Ex.: CLIENTE TESTE"},
        {"Campo": "Tipo_Pessoa", "Descricao": "Tipo de pessoa do cadastro.", "Tipo de dado": "Texto curto", "Obrigatorio?": "Nao na planilha / Sim no IXC", "Regras / Exemplo": "Use F/PF para fisica ou J/PJ para juridica. Se vazio, a automacao infere pelo documento antes de enviar."},
        {"Campo": "IE_RG", "Descricao": "Inscricao estadual ou RG do cliente.", "Tipo de dado": "Texto", "Obrigatorio?": "Nao", "Regras / Exemplo": "Pode informar ISENTO quando aplicavel."},
        {"Campo": "Contribuinte_ICMS", "Descricao": "Indica se o cliente e contribuinte de ICMS.", "Tipo de dado": "Texto curto", "Obrigatorio?": "Nao na planilha / Sim no IXC", "Regras / Exemplo": "Use N para nao contribuinte, S para contribuinte ou I para isento. Se vazio, a automacao infere o valor antes de enviar."},
        {"Campo": "Tipo_Cliente_Fiscal", "Descricao": "Tipo de cliente fiscal do IXC, enviado pela API como iss_classificacao_padrao.", "Tipo de dado": "Numero inteiro", "Obrigatorio?": "Nao na planilha / Sim no IXC", "Regras / Exemplo": "01=Comercial | 02=Industrial | 03=Prestacao de Servicos | 04=Produtor Rural | 05=Simples Nacional | 99=Outros. Se vazio, a automacao envia 99."},
        {"Campo": "Tipo_Localidade", "Descricao": "Tipo de localidade do endereco do cliente no IXC.", "Tipo de dado": "Texto curto", "Obrigatorio?": "Nao na planilha / Sim no IXC", "Regras / Exemplo": "Use U para Urbano ou R para Rural. Nao coloque UF/estado aqui. Se vazio ou valor invalido, a automacao envia U."},
        {"Campo": "CEP", "Descricao": "CEP do endereco principal do cliente.", "Tipo de dado": "Texto numerico", "Obrigatorio?": "Sim", "Regras / Exemplo": "Aceita com ou sem mascara. Ex.: 60000-000"},
        {"Campo": "Endereco", "Descricao": "Logradouro do endereco principal.", "Tipo de dado": "Texto", "Obrigatorio?": "Sim", "Regras / Exemplo": "Ex.: RUA EXEMPLO"},
        {"Campo": "Numero", "Descricao": "Numero do endereco principal.", "Tipo de dado": "Texto", "Obrigatorio?": "Nao na planilha / Sim no IXC", "Regras / Exemplo": "Use somente numeros ou SN para sem numero. Se vazio, a automacao envia SN."},
        {"Campo": "Bairro", "Descricao": "Bairro do endereco principal.", "Tipo de dado": "Texto", "Obrigatorio?": "Sim", "Regras / Exemplo": "Ex.: CENTRO"},
        {"Campo": "Cidade_ID_IXC", "Descricao": "ID numerico da cidade cadastrada no IXC.", "Tipo de dado": "Numero inteiro", "Obrigatorio?": "Sim", "Regras / Exemplo": "Use apenas o ID numerico da cidade no IXC. Ex.: 887"},
        {"Campo": "Complemento", "Descricao": "Complemento do endereco principal.", "Tipo de dado": "Texto", "Obrigatorio?": "Nao", "Regras / Exemplo": "Ex.: SALA 02"},
        {"Campo": "Referencia", "Descricao": "Referencia adicional do endereco.", "Tipo de dado": "Texto", "Obrigatorio?": "Nao", "Regras / Exemplo": "Ex.: PROXIMO AO SUPERMERCADO"},
        {"Campo": "Contato_Nome", "Descricao": "Nome do contato principal do cliente.", "Tipo de dado": "Texto", "Obrigatorio?": "Nao", "Regras / Exemplo": "Ex.: JOAO SILVA"},
        {"Campo": "Email", "Descricao": "E-mail principal do cliente.", "Tipo de dado": "Texto", "Obrigatorio?": "Sim", "Regras / Exemplo": "Ex.: contato@cliente.com.br"},
        {"Campo": "Telefone", "Descricao": "Telefone principal do cliente.", "Tipo de dado": "Texto numerico", "Obrigatorio?": "Sim", "Regras / Exemplo": "Aceita com ou sem mascara. Ex.: 85999999999"},
        {"Campo": "Tipo_Cliente_ID", "Descricao": "ID do tipo de cliente ja cadastrado no IXC.", "Tipo de dado": "Numero inteiro", "Obrigatorio?": "Sim", "Regras / Exemplo": ("Opcoes disponiveis: " + (", ".join(f"{id_} = {nome}" for id_, nome in opcoes_tipo_cliente) if opcoes_tipo_cliente else "consulte a aba Instrucoes_Ajuda") + ". Use apenas o ID numerico.")},
        {"Campo": "Tipo_Assinante_ID", "Descricao": "ID do tipo de assinante no IXC.", "Tipo de dado": "Numero inteiro", "Obrigatorio?": "Sim", "Regras / Exemplo": "Legenda comum: 1 Comercial/Industrial, 2 Poder Publico, 3 Residencial/Pessoa Fisica, 4 Publico, 5 Semi-Publico, 6 Outros. Vazio e recusado na validacao."},
        {"Campo": "Filial_ID", "Descricao": "ID da filial do IXC associada ao cliente.", "Tipo de dado": "Numero inteiro", "Obrigatorio?": "Sim", "Regras / Exemplo": ("Opcoes disponiveis: " + (", ".join(f"{id_} = {nome}" for id_, nome in opcoes_filial) if opcoes_filial else "consulte a aba Instrucoes_Ajuda") + ". Use apenas o ID numerico.")},
        {"Campo": "Vendedor_ID", "Descricao": "ID do vendedor/responsavel no IXC.", "Tipo de dado": "Numero inteiro", "Obrigatorio?": "Nao", "Regras / Exemplo": "Use apenas o ID numerico do IXC."},
        {"Campo": "Observacao", "Descricao": "Observacao administrativa enviada para o cadastro do cliente.", "Tipo de dado": "Texto", "Obrigatorio?": "Nao", "Regras / Exemplo": "Campo livre para observacoes internas."},
        {"Campo": "Ativo", "Descricao": "Define se o cliente sera criado como ativo ou inativo.", "Tipo de dado": "Texto curto", "Obrigatorio?": "Nao na planilha / Sim no IXC", "Regras / Exemplo": "Aceita S ou N. Se vazio, a automacao assume S antes de enviar."},
        {"Campo": "Permitir_Duplicidade", "Descricao": "Permite cadastrar o cliente mesmo que ja exista outro com o mesmo CNPJ/CPF no IXC.", "Tipo de dado": "Texto curto", "Obrigatorio?": "Nao", "Regras / Exemplo": "Use Sim para ignorar a verificacao de duplicidade e forcar o cadastro. Se vazio ou Nao, o sistema bloqueia o cadastro se ja houver cliente com o mesmo CNPJ/CPF ou razao social."},
        {"Campo": "Prospeccao", "Descricao": "Indica se o cliente deve ser marcado como prospeccao na aba CRM do IXC.", "Tipo de dado": "Texto curto", "Obrigatorio?": "Nao", "Regras / Exemplo": "Use Sim ou S para marcar como prospeccao, Nao ou N para nao marcar. Se vazio, o campo nao e enviado ao IXC."},
        {"Campo": "Confirmar_Cadastro", "Descricao": "Confirmacao explicita para autorizar o cadastro em massa.", "Tipo de dado": "Texto curto", "Obrigatorio?": "Sim", "Regras / Exemplo": "Digite exatamente SIM."},
    ]


def escrever_aba_ajuda(workbook, opcoes_tipo_cliente, opcoes_filial, com_orientacoes=False):
    """Cria a aba de ajuda. com_orientacoes inclui no topo como corrigir e reenviar a planilha."""
    aba = workbook.add_worksheet(ABA_AJUDA)
    formato_secao = workbook.add_format({"bold": True, "bg_color": "#1E3A5F", "font_color": "#FFFFFF", "border": 1})
    formato_titulo = workbook.add_format({"bold": True, "bg_color": "#DCFCE7", "border": 1})
    formato_nome = workbook.add_format({"bold": True, "border": 1, "valign": "top"})
    formato_celula = workbook.add_format({"border": 1, "text_wrap": True, "valign": "top"})
    for coluna, largura in enumerate([28, 60, 18, 18, 90]):
        aba.set_column(coluna, coluna, largura)

    linha = 0
    if com_orientacoes:
        aba.merge_range(linha, 0, linha, 4, "Como corrigir e reenviar esta planilha", formato_secao)
        for titulo, texto in ORIENTACOES_CORRECAO:
            linha += 1
            aba.write(linha, 0, titulo, formato_nome)
            aba.merge_range(linha, 1, linha, 4, texto, formato_celula)
        linha += 2

    campos = _instrucoes_campos(opcoes_tipo_cliente, opcoes_filial)
    for coluna, titulo in enumerate(campos[0]):
        aba.write(linha, coluna, titulo, formato_titulo)
    for campo in campos:
        linha += 1
        for coluna, valor in enumerate(campo.values()):
            aba.write(linha, coluna, valor, formato_nome if coluna == 0 else formato_celula)
    linha += 2

    for titulo, opcoes in (
        ("Opcoes disponiveis: Tipo_Cliente_ID", opcoes_tipo_cliente),
        ("Opcoes disponiveis: Filial_ID", opcoes_filial),
    ):
        aba.merge_range(linha, 0, linha, 1, titulo, formato_secao)
        aba.write(linha + 1, 0, "ID", formato_titulo)
        aba.write(linha + 1, 1, "Nome", formato_titulo)
        linha += 2
        if not opcoes:
            aba.merge_range(linha, 0, linha, 1, "Nao foi possivel carregar as opcoes do IXC. Consulte o sistema.", formato_celula)
            linha += 1
        for id_, nome in opcoes:
            aba.write(linha, 0, id_, formato_celula)
            aba.write(linha, 1, nome, formato_celula)
            linha += 1
        linha += 1
