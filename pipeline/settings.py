"""Lê o .env da raiz e abre a conexão com o banco oficial, direto ou por túnel SSH."""

from __future__ import annotations

import logging
import os
import socket
import ssl
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import pymysql
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]
ENV_PATH = ROOT / ".env"
ENV_EXAMPLE = ROOT / ".env.example"
MYSQL_REQUIRED = (
    "MYSQL_HOST",
    "MYSQL_PORT",
    "MYSQL_USER",
    "MYSQL_PASSWORD",
    "MYSQL_DATABASE",
)
SSL_MODES = ("DISABLED", "PREFERRED", "REQUIRED", "VERIFY_CA", "VERIFY_IDENTITY")
CONNECT_TIMEOUT = 15


class ConfigError(Exception):
    pass


def load_env() -> None:
    load_dotenv(ENV_PATH, override=False, encoding="utf-8")


def env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


@dataclass(frozen=True)
class MySQLConfig:
    host: str
    port: int
    user: str
    password: str
    database: str
    ssl_mode: str
    ssl_ca: str
    ssh_host: str
    ssh_port: int
    ssh_user: str
    ssh_password: str
    ssh_key_path: str

    @property
    def target(self) -> str:
        if self.ssh_host:
            return (
                f"{self.database} em {self.host}:{self.port} "
                f"pelo túnel SSH {self.ssh_user}@{self.ssh_host}:{self.ssh_port}"
            )
        return f"{self.database} em {self.host}:{self.port}"


def config_problems() -> list[str]:
    problems = [f"falta {name}" for name in MYSQL_REQUIRED if not env(name)]
    if env("MYSQL_PORT") and not env("MYSQL_PORT").isdigit():
        problems.append("MYSQL_PORT precisa ser um número")
    mode = env("MYSQL_SSL_MODE", "PREFERRED").upper()
    if mode not in SSL_MODES:
        problems.append(f"MYSQL_SSL_MODE precisa ser um de {', '.join(SSL_MODES)}")
    if mode.startswith("VERIFY_"):
        ca = env("MYSQL_SSL_CA")
        if not ca:
            problems.append(f"MYSQL_SSL_MODE={mode} pede MYSQL_SSL_CA")
        elif not Path(ca).is_file():
            problems.append(f"MYSQL_SSL_CA não existe: {ca}")
    if env("SSH_HOST"):
        if not env("SSH_USER"):
            problems.append("falta SSH_USER (SSH_HOST está preenchido)")
        if not env("SSH_PASSWORD") and not env("SSH_KEY_PATH"):
            problems.append("falta SSH_PASSWORD ou SSH_KEY_PATH (SSH_HOST está preenchido)")
        key = env("SSH_KEY_PATH")
        if key and not Path(key).expanduser().is_file():
            problems.append(f"SSH_KEY_PATH não existe: {key}")
        if not env("SSH_PORT", "22").isdigit():
            problems.append("SSH_PORT precisa ser um número")
    return problems


def missing_config_message() -> str:
    problems = config_problems()
    if not ENV_PATH.is_file() and not env("MYSQL_USER"):
        return (
            f"Não achei {ENV_PATH.name}. Copie {ENV_EXAMPLE.name} para {ENV_PATH.name} "
            "e preencha as credenciais do banco, ou rode com --sem-banco para só montar a gold."
        )
    return "Configuração do banco incompleta no .env:\n  - " + "\n  - ".join(problems)


def mysql_config() -> MySQLConfig:
    if config_problems():
        raise ConfigError(missing_config_message())
    return MySQLConfig(
        host=env("MYSQL_HOST"),
        port=int(env("MYSQL_PORT")),
        user=env("MYSQL_USER"),
        password=os.environ.get("MYSQL_PASSWORD", ""),
        database=env("MYSQL_DATABASE"),
        ssl_mode=env("MYSQL_SSL_MODE", "PREFERRED").upper(),
        ssl_ca=env("MYSQL_SSL_CA"),
        ssh_host=env("SSH_HOST"),
        ssh_port=int(env("SSH_PORT", "22")),
        ssh_user=env("SSH_USER"),
        ssh_password=os.environ.get("SSH_PASSWORD", ""),
        ssh_key_path=str(Path(env("SSH_KEY_PATH")).expanduser()) if env("SSH_KEY_PATH") else "",
    )


def ssl_context(config: MySQLConfig) -> ssl.SSLContext | None:
    if config.ssl_mode == "DISABLED":
        return None
    context = ssl.create_default_context(cafile=config.ssl_ca or None)
    if config.ssl_mode in ("PREFERRED", "REQUIRED"):
        context.check_hostname = False
        context.verify_mode = ssl.CERT_NONE
    elif config.ssl_mode == "VERIFY_CA":
        context.check_hostname = False
    return context


def require_tls(conn: pymysql.connections.Connection, config: MySQLConfig) -> None:
    if config.ssl_mode in ("DISABLED", "PREFERRED"):
        return
    with conn.cursor() as cur:
        cur.execute("SHOW SESSION STATUS LIKE 'Ssl_cipher'")
        row = cur.fetchone()
    if not row or not row[1]:
        raise ConfigError(
            f"MYSQL_SSL_MODE={config.ssl_mode}, mas o servidor não aceitou TLS. "
            "Ative o SSL no MySQL ou use MYSQL_SSL_MODE=PREFERRED."
        )


def tls_in_use(conn: pymysql.connections.Connection) -> str:
    with conn.cursor() as cur:
        cur.execute("SHOW SESSION STATUS LIKE 'Ssl_cipher'")
        row = cur.fetchone()
    return row[1] if row and row[1] else ""


def open_tunnel(config: MySQLConfig):
    from sshtunnel import SSHTunnelForwarder

    logger = logging.getLogger("etl.sshtunnel")
    for quiet in (logger, logging.getLogger("paramiko")):
        quiet.addHandler(logging.NullHandler())
        quiet.propagate = False
    tunnel = SSHTunnelForwarder(
        (config.ssh_host, config.ssh_port),
        ssh_username=config.ssh_user,
        ssh_password=config.ssh_password or None,
        ssh_pkey=config.ssh_key_path or None,
        remote_bind_address=(config.host, config.port),
        local_bind_address=("127.0.0.1", 0),
        set_keepalive=30.0,
        logger=logger,
    )
    tunnel.start()
    return tunnel


@contextmanager
def mysql_connection(config: MySQLConfig | None = None) -> Iterator[pymysql.connections.Connection]:
    config = config or mysql_config()
    tunnel = open_tunnel(config) if config.ssh_host else None
    try:
        host, port = (
            ("127.0.0.1", tunnel.local_bind_port) if tunnel else (config.host, config.port)
        )
        conn = pymysql.connect(
            host=host,
            port=port,
            user=config.user,
            password=config.password,
            database=config.database,
            charset="utf8mb4",
            autocommit=False,
            connect_timeout=CONNECT_TIMEOUT,
            ssl=ssl_context(config),
        )
        try:
            require_tls(conn, config)
            yield conn
        finally:
            conn.close()
    finally:
        if tunnel:
            tunnel.stop()


def describe_error(exc: BaseException, config: MySQLConfig) -> str:
    try:
        from sshtunnel import BaseSSHTunnelForwarderError
    except ImportError:
        BaseSSHTunnelForwarderError = ()  # type: ignore[assignment]
    if isinstance(exc, ConfigError):
        return str(exc)
    if BaseSSHTunnelForwarderError and isinstance(exc, BaseSSHTunnelForwarderError):
        return (
            f"Não abriu o túnel SSH até {config.ssh_host}:{config.ssh_port}. Confira SSH_HOST, "
            "SSH_USER e SSH_PASSWORD ou SSH_KEY_PATH, e se a porta do SSH está liberada no "
            "firewall da VPS."
        )
    if isinstance(exc, ssl.SSLError):
        return (
            f"Falha no TLS com MYSQL_SSL_MODE={config.ssl_mode}: {exc}. "
            "Confira MYSQL_SSL_CA ou use MYSQL_SSL_MODE=PREFERRED."
        )
    if isinstance(exc, (socket.timeout, TimeoutError)):
        return f"Tempo esgotado ao conectar em {config.target}."
    if isinstance(exc, pymysql.err.MySQLError) and exc.args:
        code = exc.args[0]
        origin = (
            f"'{config.user}'@'localhost' (ou '127.0.0.1'), porque pelo túnel o MySQL vê a "
            "conexão saindo da própria VPS"
            if config.ssh_host
            else f"'{config.user}'@'<seu IP público>' ou '{config.user}'@'%'"
        )
        if code == 1045:
            return (
                f"O MySQL recusou o usuário ou a senha de {config.user}. Confira MYSQL_USER e "
                f"MYSQL_PASSWORD. A conta precisa existir como {origin}."
            )
        if code == 1130:
            return f"O MySQL não aceita {config.user} vindo deste host. Crie a conta como {origin}."
        if code == 1044:
            return (
                f"{config.user} não tem acesso ao banco {config.database}, ou ele não existe. "
                "Confira MYSQL_DATABASE e o GRANT da conta de carga descrito no README."
            )
        if code == 1049:
            return f"O banco {config.database} não existe no servidor. Confira MYSQL_DATABASE."
        if code in (2003, 2002, 2013):
            if config.ssh_host:
                return (
                    f"O túnel abriu, mas o MySQL não respondeu em {config.host}:{config.port} "
                    "dentro da VPS. Confira se o MySQL está rodando e MYSQL_HOST/MYSQL_PORT."
                )
            return (
                f"Não alcancei o MySQL em {config.host}:{config.port}. Na conexão direta, a "
                "porta precisa estar liberada no firewall da Hostinger e o MySQL precisa ouvir "
                "fora de 127.0.0.1 (bind-address). Ou preencha SSH_HOST para usar o túnel."
            )
    return f"{type(exc).__name__}: {exc}"
