import os
from pathlib import Path

from decouple import config
from dotenv import load_dotenv

# ============================================
#  CARREGA VARIÁVEIS DE AMBIENTE
# ============================================
load_dotenv()
USE_AD_AUTH = os.getenv("USE_AD_AUTH", "false").lower() == "true"

if USE_AD_AUTH:
    try:
        import ldap
        from django_auth_ldap.config import LDAPSearch

        # Certificado do AD e emitido por CA interna, ausente na cadeia de
        # confianca do container (decisao do dono do produto em 2026-07-21).
        # Para URIs ldaps://, o handshake TLS ocorre dentro de ldap.initialize(),
        # antes de AUTH_LDAP_CONNECTION_OPTIONS ser aplicado na conexao — por
        # isso a verificacao de certificado precisa ser desativada aqui, como
        # opcao global do modulo ldap, e nao apenas via AUTH_LDAP_CONNECTION_OPTIONS.
        ldap.set_option(ldap.OPT_X_TLS_REQUIRE_CERT, ldap.OPT_X_TLS_NEVER)
        ldap.set_option(ldap.OPT_X_TLS_NEWCTX, 0)
    except ImportError:
        USE_AD_AUTH = False

# Build paths inside the project
BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = config('SECRET_KEY')

# SEGURANÇA: Mude para False em produção para o WhiteNoise funcionar 100%
DEBUG = False

ALLOWED_HOSTS = ['*'] 

# ============================================
#  APLICAÇÕES (INSTALLED_APPS)
# ============================================
INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'rest_framework',
    
    # Suas Apps
    'apps.core',
    'apps.auditoria',
    'apps.leads',
    'apps.partners',
    'apps.clientes',
    'apps.core_admin',
    'apps.backoffice',
    'apps.integracoes_api',
    'apps.escolas',
]

# ============================================
#  MIDDLEWARES
# ============================================
MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'whitenoise.middleware.WhiteNoiseMiddleware', # Essencial para arquivos estáticos
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'apps.core.middleware.RestoreBackupUploadGuardMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'], 
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.debug',
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'apps.core_admin.context_processors.automacoes_realocadas',
                'apps.leads.context_processors.setores_disponiveis',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'

# ==========================================
# 💾 BANCO DE DADOS (MySQL)
# ==========================================
DATABASES = {
    'default': {
        'ENGINE': 'django.db.backends.mysql',
        'NAME': config('DB_NAME', default='speed_prod'),
        'USER': config('DB_USER', default='speed_app'),
        'PASSWORD': config('DB_PASSWORD'),
        'HOST': config('DB_HOST', default='speed_db'),
        'PORT': config('DB_PORT', default='3306'),
        'OPTIONS': {
            'init_command': "SET sql_mode='STRICT_TRANS_TABLES'",
            'charset': 'utf8mb4',
        },
    }
}

# ============================================
# 🌐 CONFIGURAÇÃO DE AUTENTICAÇÃO (AD / LDAP)
# ============================================
if USE_AD_AUTH:
    AUTHENTICATION_BACKENDS = [
        "django_auth_ldap.backend.LDAPBackend",
        "django.contrib.auth.backends.ModelBackend",
    ]

    AUTH_LDAP_SERVER_URI = os.getenv("AD_SERVER_URI")
    AUTH_LDAP_BIND_DN = os.getenv("AD_BIND_DN")
    AUTH_LDAP_BIND_PASSWORD = os.getenv("AD_BIND_PASSWORD")

    # Busca de usuários
    AUTH_LDAP_USER_SEARCH = LDAPSearch(
        os.getenv("AD_USER_SEARCH_BASE"),
        ldap.SCOPE_SUBTREE,
        "(sAMAccountName=%(user)s)",
    )

    # --- TRAVA DE SEGURANÇA POR GRUPO ---
    # Somente usuários deste grupo no AD poderão logar no SGP Speed
# --- TRAVA DE SEGURANÇA POR GRUPO ---
    # Comente a linha abaixo para permitir que qualquer usuário do AD logue
    # Quando o grupo for criado, é só remover o '#' abaixo.
    
    # AUTH_LDAP_REQUIRE_GROUP = "CN=Acesso_SGP,OU=Grupos,DC=howbe,DC=local"

    # Configurações de Grupo
    #AUTH_LDAP_GROUP_SEARCH = LDAPSearch(
    #    os.getenv("AD_GROUP_SEARCH_BASE"),
    #    ldap.SCOPE_SUBTREE,
    #    "(objectClass=group)",
    #)
    #AUTH_LDAP_GROUP_TYPE = ActiveDirectoryGroupType()

    # Mapeamento de atributos (Corrigido: displayName para pegar nome completo)
    AUTH_LDAP_USER_ATTR_MAP = {
        "first_name": "displayName", 
        "last_name": "sn",
        "email": "mail",
    }

    # DE:
    #AUTH_LDAP_ALWAYS_UPDATE_USER = True
    #AUTH_LDAP_MIRROR_GROUPS = True

    # PARA:
    AUTH_LDAP_ALWAYS_UPDATE_USER = False
    AUTH_LDAP_MIRROR_GROUPS = False

    AUTH_LDAP_USER_DOMAIN = os.getenv("AD_DEFAULT_DOMAIN")

    # Sistema roda apenas em intranet; certificado do AD e emitido por CA
    # interna nao presente na cadeia de confianca do container, entao a
    # verificacao de certificado da conexao LDAPS e desativada (decisao do
    # usuario/dono do produto em 2026-07-21).
    AUTH_LDAP_CONNECTION_OPTIONS = {
        ldap.OPT_REFERRALS: 0,
        ldap.OPT_X_TLS_REQUIRE_CERT: ldap.OPT_X_TLS_NEVER,
        ldap.OPT_X_TLS_NEWCTX: 0,
    }
else:
    AUTHENTICATION_BACKENDS = [
        "django.contrib.auth.backends.ModelBackend",
    ]

# ==========================================
# 📁 ARQUIVOS ESTÁTICOS E MÍDIA
# ==========================================
STATIC_URL = 'static/'

# Onde o Django busca arquivos durante o desenvolvimento
STATICFILES_DIRS = [
    os.path.join(BASE_DIR, 'static'),
]

# Onde o Django joga os arquivos para o servidor ler (Produção)
STATIC_ROOT = os.path.join(BASE_DIR, 'staticfiles')

# Armazenamento com compressão para performance
STATICFILES_STORAGE = 'whitenoise.storage.CompressedManifestStaticFilesStorage'

MEDIA_URL = '/media/'
MEDIA_ROOT = os.path.join(BASE_DIR, 'media')

# ==========================================
# 🌍 LOCALIZAÇÃO E SEGURANÇA
# ==========================================
LANGUAGE_CODE = 'pt-br'
TIME_ZONE = 'America/Fortaleza'
USE_I18N = True
USE_TZ = False

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'
AUTH_USER_MODEL = 'core.User'

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator'},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LOGIN_URL = 'login'
LOGIN_REDIRECT_URL = 'home'
LOGOUT_REDIRECT_URL = 'login'

# Segurança de Sessão (10 minutos)
SESSION_COOKIE_AGE = 1800
SESSION_SAVE_EVERY_REQUEST = True
SESSION_EXPIRE_AT_BROWSER_CLOSE = True

# Cookies com nome proprio: o navegador nao separa cookies por porta, e outros sistemas
# Django no mesmo host (ex.: 192.168.90.109 / localhost) usam "sessionid"/"csrftoken".
# Uma aba aberta em outro sistema sobrescrevia o cookie e deslogava o usuario (403 no meio
# do cadastro de clientes IXC em 15/12/2026).
SESSION_COOKIE_NAME = "sgpspeed_sessionid"
CSRF_COOKIE_NAME = "sgpspeed_csrftoken"

CSRF_TRUSTED_ORIGINS = [
    "http://localhost:8003",
    "http://127.0.0.1:8003",
    "http://192.168.90.202:8090",
    "http://192.168.90.202:8091",
    "http://192.168.90.203:8091",
]

# Restore de backup pode enviar arquivos grandes; sem isso o Django pode devolver 400
# antes da view receber o POST.
DATA_UPLOAD_MAX_MEMORY_SIZE = None
FILE_UPLOAD_MAX_MEMORY_SIZE = 1024
FILE_UPLOAD_HANDLERS = [
    "django.core.files.uploadhandler.TemporaryFileUploadHandler",
]

LOGGING = {
    "version": 1,
    "disable_existing_loggers": False,
    "handlers": {
        "console": {
            "class": "logging.StreamHandler",
        },
    },
    "loggers": {
        "django.request": {
            "handlers": ["console"],
            "level": "ERROR",
            "propagate": False,
        },
        "django.security": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
        "apps.core.middleware": {
            "handlers": ["console"],
            "level": "WARNING",
            "propagate": False,
        },
        "apps.core_admin": {
            "handlers": ["console"],
            "level": "ERROR",
            "propagate": False,
        },
        "apps.backoffice": {
            "handlers": ["console"],
            "level": "ERROR",
            "propagate": False,
        },
    },
}

# ==========================================
# EMAIL / SMTP
# ==========================================
EMAIL_BACKEND = config('EMAIL_BACKEND', default='django.core.mail.backends.smtp.EmailBackend')
EMAIL_HOST = config('EMAIL_HOST', default='')
EMAIL_PORT = config('EMAIL_PORT', default=587, cast=int)
EMAIL_HOST_USER = config('EMAIL_HOST_USER', default='')
EMAIL_HOST_PASSWORD = config('EMAIL_HOST_PASSWORD', default='')
EMAIL_USE_TLS = config('EMAIL_USE_TLS', default=True, cast=bool)
EMAIL_USE_SSL = config('EMAIL_USE_SSL', default=False, cast=bool)
EMAIL_TIMEOUT = config('EMAIL_TIMEOUT', default=30, cast=int)
DEFAULT_FROM_EMAIL = config('DEFAULT_FROM_EMAIL', default=config('ADMIN_EMAIL', default='noreply@localhost'))
SERVER_EMAIL = config('SERVER_EMAIL', default=DEFAULT_FROM_EMAIL)

# ==========================================
# MICROSOFT GRAPH / RESPOSTAS DE E-MAIL
# ==========================================
GRAPH_EMAIL_REPLIES_ENABLED = config('GRAPH_EMAIL_REPLIES_ENABLED', default=False, cast=bool)
GRAPH_EMAIL_REPLIES_CLIENT_ID = config('GRAPH_EMAIL_REPLIES_CLIENT_ID', default='')
GRAPH_EMAIL_REPLIES_CLIENT_SECRET = config('GRAPH_EMAIL_REPLIES_CLIENT_SECRET', default='')
GRAPH_EMAIL_REPLIES_TENANT_ID = config('GRAPH_EMAIL_REPLIES_TENANT_ID', default='')
GRAPH_EMAIL_REPLIES_MAILBOX = config('GRAPH_EMAIL_REPLIES_MAILBOX', default=DEFAULT_FROM_EMAIL)
GRAPH_EMAIL_REPLIES_INITIAL_LOOKBACK_DAYS = config('GRAPH_EMAIL_REPLIES_INITIAL_LOOKBACK_DAYS', default=15, cast=int)
GRAPH_EMAIL_REPLIES_TIMEOUT = config('GRAPH_EMAIL_REPLIES_TIMEOUT', default=30, cast=int)
GRAPH_EMAIL_REPLIES_MAX_PAGES_PER_RUN = config('GRAPH_EMAIL_REPLIES_MAX_PAGES_PER_RUN', default=20, cast=int)

REST_FRAMEWORK = {
    "DEFAULT_SCHEMA_CLASS": "apps.integracoes_api.schema.IntegracoesApiSchema",
    "DEFAULT_PAGINATION_CLASS": "rest_framework.pagination.PageNumberPagination",
    "PAGE_SIZE": 20,
}
