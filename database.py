"""Small MySQL helper module. All database work uses direct SQL (no ORM)."""

import mysql.connector
from flask import current_app, g


def get_db():
    """Return one MySQL connection for the current Flask request."""
    if "db_connection" not in g:
        g.db_connection = mysql.connector.connect(
            host=current_app.config["DB_HOST"],
            port=current_app.config["DB_PORT"],
            user=current_app.config["DB_USER"],
            password=current_app.config["DB_PASSWORD"],
            database=current_app.config["DB_NAME"],
            charset="utf8mb4",
            use_unicode=True,
            autocommit=True,
        )
    return g.db_connection


def close_db(_error=None):
    """Close the request's database connection, if one was opened."""
    connection = g.pop("db_connection", None)
    if connection is not None and connection.is_connected():
        connection.close()


def query_all(sql, params=()):
    connection = get_db()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(sql, params)
        return cursor.fetchall()
    finally:
        cursor.close()


def query_one(sql, params=()):
    connection = get_db()
    cursor = connection.cursor(dictionary=True)
    try:
        cursor.execute(sql, params)
        return cursor.fetchone()
    finally:
        cursor.close()


def execute(sql, params=()):
    """Run one INSERT, UPDATE or DELETE and commit it."""
    connection = get_db()
    cursor = connection.cursor()
    try:
        cursor.execute(sql, params)
        connection.commit()
        return cursor.lastrowid, cursor.rowcount
    except Exception:
        connection.rollback()
        raise
    finally:
        cursor.close()
