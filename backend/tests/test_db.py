from app.db import sqlalchemy_url


def test_host_style_postgres_urls_use_the_psycopg_3_driver():
    assert sqlalchemy_url("postgresql://u:p@db/parity") == "postgresql+psycopg://u:p@db/parity"
    assert sqlalchemy_url("postgres://u:p@db/parity") == "postgresql+psycopg://u:p@db/parity"
    assert sqlalchemy_url("postgresql+psycopg://u:p@db/parity") == "postgresql+psycopg://u:p@db/parity"
