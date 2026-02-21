import sqlite3


def conectar():
    return sqlite3.connect("banco.db")


def criar_banco():
    conn = conectar()
    c = conn.cursor()

    c.execute(
        """
    CREATE TABLE IF NOT EXISTS funcionarios (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        nome TEXT UNIQUE NOT NULL,
        senha_hash TEXT NOT NULL,
        carga_diaria_min INTEGER NOT NULL DEFAULT 420
    )
    """
    )

    c.execute(
        """
    CREATE TABLE IF NOT EXISTS registros (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        funcionario_id INTEGER NOT NULL,
        data TEXT NOT NULL,
        hora TEXT NOT NULL,
        tipo INTEGER NOT NULL,
        FOREIGN KEY(funcionario_id) REFERENCES funcionarios(id)
    )
    """
    )

    conn.commit()
    conn.close()


def get_carga(funcionario_id):
    conn = conectar()
    c = conn.cursor()
    c.execute("SELECT carga_diaria_min FROM funcionarios WHERE id=?", (funcionario_id,))
    carga = c.fetchone()[0]
    conn.close()
    return carga


def registros_do_dia(funcionario_id, data):
    conn = conectar()
    c = conn.cursor()
    c.execute(
        """
        SELECT hora FROM registros
        WHERE funcionario_id=? AND data=?
        ORDER BY hora
    """,
        (funcionario_id, data),
    )
    dados = [r[0] for r in c.fetchall()]
    conn.close()
    return dados
