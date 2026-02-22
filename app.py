from flask import Flask, render_template, request, redirect, session, send_file
import sqlite3
from datetime import datetime, date
from werkzeug.security import generate_password_hash, check_password_hash
from openpyxl import Workbook
from io import BytesIO

app = Flask(__name__)
app.secret_key = "troque_essa_chave_em_producao"

CARGA_DIARIA_MIN = 420  # 7 horas


# ------------------------
# BANCO
# ------------------------

def conectar():
    conn = sqlite3.connect("banco.db")
    conn.row_factory = sqlite3.Row
    return conn


def criar_banco():
    conn = conectar()
    c = conn.cursor()

    c.execute(
        """
        CREATE TABLE IF NOT EXISTS funcionarios (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            nome TEXT UNIQUE NOT NULL,
            senha_hash TEXT NOT NULL,
            carga_diaria_min INTEGER NOT NULL DEFAULT 420,
            is_admin INTEGER NOT NULL DEFAULT 0
        )
        """
    )

    # Migracao para bancos antigos sem a coluna is_admin
    c.execute("PRAGMA table_info(funcionarios)")
    colunas = {row[1] for row in c.fetchall()}
    if "is_admin" not in colunas:
        c.execute("ALTER TABLE funcionarios ADD COLUMN is_admin INTEGER NOT NULL DEFAULT 0")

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


# ------------------------
# UTILIDADES
# ------------------------

def minutos_para_hhmm(minutos):
    sinal = "-" if minutos < 0 else ""
    minutos = abs(minutos)
    horas = minutos // 60
    mins = minutos % 60
    return f"{sinal}{horas:02d}:{mins:02d}"


def mes_atual():
    hoje = date.today()
    return f"{hoje.year:04d}-{hoje.month:02d}"


def get_carga(funcionario_id):
    conn = conectar()
    c = conn.cursor()
    c.execute("SELECT carga_diaria_min FROM funcionarios WHERE id=?", (funcionario_id,))
    row = c.fetchone()
    conn.close()
    return row["carga_diaria_min"] if row else CARGA_DIARIA_MIN


def listar_funcionarios(incluir_admin=True):
    conn = conectar()
    c = conn.cursor()

    sql = """
        SELECT f.id, f.nome, f.carga_diaria_min, f.is_admin, COUNT(r.id) AS total_registros
        FROM funcionarios f
        LEFT JOIN registros r ON r.funcionario_id = f.id
    """

    if not incluir_admin:
        sql += " WHERE f.is_admin = 0"

    sql += " GROUP BY f.id, f.nome, f.carga_diaria_min, f.is_admin ORDER BY f.nome"

    c.execute(sql)
    rows = c.fetchall()
    conn.close()
    return rows


def obter_funcionario(funcionario_id):
    conn = conectar()
    c = conn.cursor()
    c.execute(
        "SELECT id, nome, carga_diaria_min, is_admin FROM funcionarios WHERE id=?",
        (funcionario_id,),
    )
    row = c.fetchone()
    conn.close()
    return row


def exigir_login():
    return "user_id" in session


def exigir_admin():
    return exigir_login() and session.get("is_admin", 0) == 1


# ------------------------
# CALCULO
# ------------------------

def registros_do_dia(funcionario_id, data_ref):
    registros = registros_do_dia_detalhado(funcionario_id, data_ref)
    return [r["hora"] for r in registros]


def registros_do_dia_detalhado(funcionario_id, data_ref):
    conn = conectar()
    c = conn.cursor()
    c.execute(
        """
        SELECT hora, tipo, id FROM registros
        WHERE funcionario_id=? AND data=?
        ORDER BY tipo, hora, id
        """,
        (funcionario_id, data_ref),
    )
    dados = c.fetchall()
    conn.close()
    return dados


def calcular_minutos(horas):
    if len(horas) < 2:
        return 0

    tempos = [datetime.strptime(h, "%H:%M:%S") for h in horas]

    if len(horas) == 2:
        return int((tempos[1] - tempos[0]).seconds / 60)

    if len(horas) >= 4:
        total = int((tempos[1] - tempos[0]).seconds / 60)
        total += int((tempos[3] - tempos[2]).seconds / 60)
        return total

    return int((tempos[1] - tempos[0]).seconds / 60)


def saldo_dia(funcionario_id, data_ref):
    horas = registros_do_dia(funcionario_id, data_ref)
    trabalhado = calcular_minutos(horas)
    return trabalhado - get_carga(funcionario_id)


def dados_relatorio_funcionario(funcionario_id, mes):
    conn = conectar()
    c = conn.cursor()
    c.execute(
        """
        SELECT DISTINCT data FROM registros
        WHERE funcionario_id=? AND substr(data,1,7)=?
        ORDER BY data
        """,
        (funcionario_id, mes),
    )
    datas = [r["data"] for r in c.fetchall()]
    conn.close()

    relatorio = []
    banco_total = 0

    for data_ref in datas:
        registros = registros_do_dia_detalhado(funcionario_id, data_ref)
        horas = [r["hora"] for r in registros]
        minutos = calcular_minutos(horas)
        saldo = minutos - get_carga(funcionario_id)
        banco_total += saldo
        marcacoes = classificar_marcacoes(registros)

        relatorio.append(
            {
                "data": data_ref,
                "horas": horas,
                "entrada": marcacoes["entrada"],
                "saida_almoco": marcacoes["saida_almoco"],
                "volta_almoco": marcacoes["volta_almoco"],
                "saida_final": marcacoes["saida_final"],
                "trabalhado_min": minutos,
                "saldo_min": saldo,
                "trabalhado": minutos_para_hhmm(minutos),
                "saldo": minutos_para_hhmm(saldo),
            }
        )

    return relatorio, banco_total


def normalizar_hora(valor):
    texto = (valor or "").strip()
    formatos = ("%H:%M:%S", "%H:%M")
    for formato in formatos:
        try:
            return datetime.strptime(texto, formato).strftime("%H:%M:%S")
        except ValueError:
            continue
    return None


def classificar_marcacoes(horas):
    entrada = None
    saida_almoco = None
    volta_almoco = None
    saida_final = None

    for registro in horas:
        tipo = int(registro["tipo"])
        if tipo == 1 and entrada is None:
            entrada = registro["hora"]
        elif tipo == 2 and saida_almoco is None:
            saida_almoco = registro["hora"]
        elif tipo == 3 and volta_almoco is None:
            volta_almoco = registro["hora"]
        elif tipo == 4 and saida_final is None:
            saida_final = registro["hora"]

    return {
        "entrada": entrada,
        "saida_almoco": saida_almoco,
        "volta_almoco": volta_almoco,
        "saida_final": saida_final,
    }


def data_valida(data_ref):
    try:
        datetime.strptime(data_ref, "%Y-%m-%d")
        return True
    except ValueError:
        return False


def reordenar_tipos_registros(funcionario_id, data_ref):
    conn = conectar()
    c = conn.cursor()
    c.execute(
        """
        SELECT id FROM registros
        WHERE funcionario_id=? AND data=?
        ORDER BY hora, id
        """,
        (funcionario_id, data_ref),
    )
    ids = [row["id"] for row in c.fetchall()]
    if len(ids) == 2:
        tipos = [1, 4]
    elif len(ids) == 3:
        tipos = [1, 2, 3]
    else:
        tipos = list(range(1, len(ids) + 1))

    for idx, registro_id in enumerate(ids):
        c.execute("UPDATE registros SET tipo=? WHERE id=?", (tipos[idx], registro_id))
    conn.commit()
    conn.close()


# ------------------------
# LOGIN
# ------------------------

@app.route("/", methods=["GET", "POST"])
def login():
    if exigir_login():
        if session.get("is_admin", 0) == 1:
            return redirect("/admin/funcionarios")
        return redirect("/dashboard")

    erro = None

    if request.method == "POST":
        nome = request.form.get("nome", "").strip()
        senha = request.form.get("senha", "")

        if not nome or not senha:
            erro = "Informe usuario e senha."
        else:
            conn = conectar()
            c = conn.cursor()
            c.execute("SELECT id, nome, senha_hash, is_admin FROM funcionarios WHERE nome=?", (nome,))
            user = c.fetchone()
            conn.close()

            if user and check_password_hash(user["senha_hash"], senha):
                session["user_id"] = user["id"]
                session["nome"] = user["nome"]
                session["is_admin"] = int(user["is_admin"])

                if session["is_admin"] == 1:
                    return redirect("/admin/funcionarios")
                return redirect("/dashboard")

            erro = "Usuario ou senha invalidos."

    return render_template("login.html", erro=erro)


@app.route("/logout")
def logout():
    session.clear()
    return redirect("/")


# ------------------------
# DASHBOARD FUNCIONARIO
# ------------------------

@app.route("/dashboard")
def dashboard():
    if not exigir_login():
        return redirect("/")

    hoje = datetime.now().strftime("%Y-%m-%d")
    registros = registros_do_dia_detalhado(session["user_id"], hoje)
    horas = [r["hora"] for r in registros]
    minutos = calcular_minutos(horas)
    saldo = saldo_dia(session["user_id"], hoje)
    _, banco_mes_min = dados_relatorio_funcionario(session["user_id"], mes_atual())
    classificado = classificar_marcacoes(registros)
    marcacoes = [
        {
            "etapa": "Entrada",
            "hora": classificado["entrada"],
            "concluida": classificado["entrada"] is not None,
        },
        {
            "etapa": "Saida para almoco (opcional)",
            "hora": classificado["saida_almoco"],
            "concluida": classificado["saida_almoco"] is not None,
        },
        {
            "etapa": "Volta do almoco (se saiu)",
            "hora": classificado["volta_almoco"],
            "concluida": classificado["volta_almoco"] is not None,
        },
        {
            "etapa": "Saida final",
            "hora": classificado["saida_final"],
            "concluida": classificado["saida_final"] is not None,
        },
    ]

    erro = request.args.get("erro")
    sucesso = request.args.get("ok")
    escolher_segunda = (
        classificado["entrada"] is not None
        and classificado["saida_almoco"] is None
        and classificado["volta_almoco"] is None
        and classificado["saida_final"] is None
    )

    if classificado["entrada"] is None:
        proxima_acao = "Entrada"
    elif classificado["saida_final"] is not None:
        proxima_acao = "Expediente finalizado"
    elif classificado["saida_almoco"] is None:
        proxima_acao = "Saida para almoco ou Saida final"
    elif classificado["volta_almoco"] is None:
        proxima_acao = "Volta do almoco"
    elif classificado["saida_final"] is None:
        proxima_acao = "Saida final"
    else:
        proxima_acao = "Expediente finalizado"

    return render_template(
        "dashboard.html",
        nome=session["nome"],
        hoje=hoje,
        registros=horas,
        trabalhado=minutos_para_hhmm(minutos),
        saldo=minutos_para_hhmm(saldo),
        banco_mes=minutos_para_hhmm(banco_mes_min),
        marcacoes=marcacoes,
        proxima_acao=proxima_acao,
        escolher_segunda=escolher_segunda,
        erro=erro,
        sucesso=sucesso,
        is_admin=session.get("is_admin", 0) == 1,
    )


@app.route("/bater_ponto")
def bater_ponto():
    if not exigir_login():
        return redirect("/")

    agora = datetime.now()
    data_ref = agora.strftime("%Y-%m-%d")
    hora = agora.strftime("%H:%M:%S")
    acao = request.args.get("acao")

    conn = conectar()
    c = conn.cursor()

    c.execute(
        """
        SELECT hora FROM registros
        WHERE funcionario_id=? AND data=?
        ORDER BY hora DESC, id DESC
        LIMIT 1
        """,
        (session["user_id"], data_ref),
    )
    ultimo = c.fetchone()

    if ultimo:
        ultimo_horario = datetime.strptime(ultimo["hora"], "%H:%M:%S")
        diferenca = (agora - ultimo_horario).seconds

        if diferenca < 30:
            conn.close()
            return "Espere pelo menos 30 segundos para registrar novamente."

    registros = registros_do_dia_detalhado(session["user_id"], data_ref)
    tipos = {int(r["tipo"]) for r in registros}
    qtd = len(registros)

    if 4 in tipos:
        conn.close()
        return redirect("/dashboard?erro=Expediente+ja+finalizado+hoje.")

    if qtd >= 4:
        conn.close()
        return "Limite diario de 4 registros atingido."

    if qtd == 0:
        tipo = 1
    elif qtd == 1 and 1 in tipos:
        if acao == "saida_almoco":
            tipo = 2
        elif acao == "saida_final":
            tipo = 4
        else:
            conn.close()
            return redirect("/dashboard?erro=Escolha+se+a+2a+batida+e+saida+almoco+ou+saida+final.")
    elif qtd == 2 and 2 in tipos:
        tipo = 3
    elif qtd == 3 and 3 in tipos:
        tipo = 4
    else:
        conn.close()
        return redirect("/dashboard?erro=Sequencia+de+batidas+invalida.+Procure+o+ADM.")

    c.execute(
        """
        INSERT INTO registros (funcionario_id, data, hora, tipo)
        VALUES (?, ?, ?, ?)
        """,
        (session["user_id"], data_ref, hora, tipo),
    )

    conn.commit()
    conn.close()

    return redirect("/dashboard?ok=1")


@app.route("/relatorio")
def relatorio():
    if not exigir_login():
        return redirect("/")

    mes = request.args.get("mes") or mes_atual()
    rel, banco_total = dados_relatorio_funcionario(session["user_id"], mes)

    return render_template(
        "relatorio.html",
        mes=mes,
        relatorio=rel,
        banco=minutos_para_hhmm(banco_total),
        is_admin=session.get("is_admin", 0) == 1,
    )


# ------------------------
# ADMIN
# ------------------------

@app.route("/admin/funcionarios", methods=["GET", "POST"])
def admin_funcionarios():
    if not exigir_admin():
        return redirect("/")

    erro = request.args.get("erro")
    sucesso = request.args.get("ok") == "1"

    if request.method == "POST":
        nome = request.form.get("nome", "").strip()
        senha = request.form.get("senha", "")
        carga_texto = request.form.get("carga_diaria_min", str(CARGA_DIARIA_MIN)).strip()

        if not nome or not senha:
            erro = "Nome e senha sao obrigatorios."
        else:
            try:
                carga_diaria_min = int(carga_texto)
                if carga_diaria_min <= 0:
                    raise ValueError
            except ValueError:
                erro = "Carga diaria invalida. Use minutos positivos."
            else:
                conn = conectar()
                c = conn.cursor()
                try:
                    c.execute(
                        """
                        INSERT INTO funcionarios (nome, senha_hash, carga_diaria_min, is_admin)
                        VALUES (?, ?, ?, 0)
                        """,
                        (nome, generate_password_hash(senha), carga_diaria_min),
                    )
                    conn.commit()
                    conn.close()
                    return redirect("/admin/funcionarios?ok=1")
                except sqlite3.IntegrityError:
                    conn.close()
                    erro = "Ja existe um funcionario com esse nome."

    funcionarios = listar_funcionarios(incluir_admin=True)

    return render_template(
        "admin_funcionarios.html",
        funcionarios=funcionarios,
        erro=erro,
        sucesso=sucesso,
    )


@app.route("/admin/funcionarios/<int:funcionario_id>/editar", methods=["GET", "POST"])
def admin_editar_funcionario(funcionario_id):
    if not exigir_admin():
        return redirect("/")

    funcionario = obter_funcionario(funcionario_id)
    if not funcionario:
        return redirect("/admin/funcionarios?erro=Funcionario+nao+encontrado.")

    erro = None

    if request.method == "POST":
        nome = request.form.get("nome", "").strip()
        senha = request.form.get("senha", "")
        carga_texto = request.form.get("carga_diaria_min", "").strip()

        if not nome:
            erro = "Nome de usuario e obrigatorio."
        else:
            try:
                carga_diaria_min = int(carga_texto)
                if carga_diaria_min <= 0:
                    raise ValueError
            except ValueError:
                erro = "Carga diaria invalida. Use minutos positivos."

        if not erro:
            conn = conectar()
            c = conn.cursor()
            try:
                if senha:
                    c.execute(
                        """
                        UPDATE funcionarios
                        SET nome=?, senha_hash=?, carga_diaria_min=?
                        WHERE id=?
                        """,
                        (nome, generate_password_hash(senha), carga_diaria_min, funcionario_id),
                    )
                else:
                    c.execute(
                        """
                        UPDATE funcionarios
                        SET nome=?, carga_diaria_min=?
                        WHERE id=?
                        """,
                        (nome, carga_diaria_min, funcionario_id),
                    )
                conn.commit()
            except sqlite3.IntegrityError:
                erro = "Ja existe um usuario com esse nome."
            finally:
                conn.close()

        if not erro:
            if session.get("user_id") == funcionario_id:
                session["nome"] = nome
            return redirect("/admin/funcionarios?ok=1")

        funcionario = obter_funcionario(funcionario_id)

    return render_template("admin_editar_funcionario.html", funcionario=funcionario, erro=erro)


@app.route("/admin/funcionarios/<int:funcionario_id>/excluir", methods=["POST"])
def admin_excluir_funcionario(funcionario_id):
    if not exigir_admin():
        return redirect("/")

    if session.get("user_id") == funcionario_id:
        return redirect("/admin/funcionarios?erro=Voce+nao+pode+excluir+seu+proprio+usuario.")

    funcionario = obter_funcionario(funcionario_id)
    if not funcionario:
        return redirect("/admin/funcionarios?erro=Funcionario+nao+encontrado.")

    if int(funcionario["is_admin"]) == 1:
        return redirect("/admin/funcionarios?erro=Exclusao+de+ADM+nao+permitida.")

    conn = conectar()
    c = conn.cursor()
    c.execute("DELETE FROM registros WHERE funcionario_id=?", (funcionario_id,))
    c.execute("DELETE FROM funcionarios WHERE id=?", (funcionario_id,))
    conn.commit()
    conn.close()

    return redirect("/admin/funcionarios?ok=1")


@app.route("/admin/relatorio")
def admin_relatorio():
    if not exigir_admin():
        return redirect("/")

    mes = request.args.get("mes") or mes_atual()
    funcionarios = listar_funcionarios(incluir_admin=False)

    funcionario_id = request.args.get("funcionario_id", type=int)
    if funcionario_id is None and funcionarios:
        funcionario_id = funcionarios[0]["id"]

    funcionario_nome = None
    rel = []
    banco_total = 0

    if funcionario_id:
        conn = conectar()
        c = conn.cursor()
        c.execute("SELECT nome FROM funcionarios WHERE id=?", (funcionario_id,))
        row = c.fetchone()
        conn.close()

        if row:
            funcionario_nome = row["nome"]
            rel, banco_total = dados_relatorio_funcionario(funcionario_id, mes)

    return render_template(
        "admin_relatorio.html",
        mes=mes,
        funcionarios=funcionarios,
        funcionario_id=funcionario_id,
        funcionario_nome=funcionario_nome,
        relatorio=rel,
        banco=minutos_para_hhmm(banco_total),
    )


@app.route("/admin/ajustes", methods=["GET", "POST"])
def admin_ajustes():
    if not exigir_admin():
        return redirect("/")

    funcionarios = listar_funcionarios(incluir_admin=False)
    hoje = datetime.now().strftime("%Y-%m-%d")

    if request.method == "POST":
        funcionario_id = request.form.get("funcionario_id", type=int)
        data_ref = request.form.get("data", "").strip()
        acao = request.form.get("acao", "").strip()

        if not funcionario_id or not data_valida(data_ref):
            return redirect("/admin/ajustes?erro=Funcionario+ou+data+invalidos.")

        funcionario = obter_funcionario(funcionario_id)
        if not funcionario or int(funcionario["is_admin"]) == 1:
            return redirect("/admin/ajustes?erro=Funcionario+invalido.")

        conn = conectar()
        c = conn.cursor()

        if acao == "adicionar":
            hora = normalizar_hora(request.form.get("hora"))
            if not hora:
                conn.close()
                return redirect(
                    f"/admin/ajustes?funcionario_id={funcionario_id}&data={data_ref}&erro=Hora+invalida."
                )

            c.execute(
                "SELECT COUNT(*) AS qtd FROM registros WHERE funcionario_id=? AND data=?",
                (funcionario_id, data_ref),
            )
            qtd = c.fetchone()["qtd"]
            if qtd >= 4:
                conn.close()
                return redirect(
                    f"/admin/ajustes?funcionario_id={funcionario_id}&data={data_ref}&erro=Limite+de+4+registros+por+dia."
                )

            c.execute(
                """
                INSERT INTO registros (funcionario_id, data, hora, tipo)
                VALUES (?, ?, ?, ?)
                """,
                (funcionario_id, data_ref, hora, qtd + 1),
            )
            conn.commit()
            conn.close()
            reordenar_tipos_registros(funcionario_id, data_ref)
            return redirect(
                f"/admin/ajustes?funcionario_id={funcionario_id}&data={data_ref}&ok=1"
            )

        registro_id = request.form.get("registro_id", type=int)
        if not registro_id:
            conn.close()
            return redirect(
                f"/admin/ajustes?funcionario_id={funcionario_id}&data={data_ref}&erro=Registro+invalido."
            )

        c.execute(
            "SELECT id FROM registros WHERE id=? AND funcionario_id=? AND data=?",
            (registro_id, funcionario_id, data_ref),
        )
        registro = c.fetchone()

        if not registro:
            conn.close()
            return redirect(
                f"/admin/ajustes?funcionario_id={funcionario_id}&data={data_ref}&erro=Registro+nao+encontrado."
            )

        if acao == "atualizar":
            hora = normalizar_hora(request.form.get("hora"))
            if not hora:
                conn.close()
                return redirect(
                    f"/admin/ajustes?funcionario_id={funcionario_id}&data={data_ref}&erro=Hora+invalida."
                )

            c.execute("UPDATE registros SET hora=? WHERE id=?", (hora, registro_id))
            conn.commit()
            conn.close()
            reordenar_tipos_registros(funcionario_id, data_ref)
            return redirect(
                f"/admin/ajustes?funcionario_id={funcionario_id}&data={data_ref}&ok=1"
            )

        if acao == "excluir":
            c.execute("DELETE FROM registros WHERE id=?", (registro_id,))
            conn.commit()
            conn.close()
            reordenar_tipos_registros(funcionario_id, data_ref)
            return redirect(
                f"/admin/ajustes?funcionario_id={funcionario_id}&data={data_ref}&ok=1"
            )

        conn.close()
        return redirect(
            f"/admin/ajustes?funcionario_id={funcionario_id}&data={data_ref}&erro=Acao+invalida."
        )

    funcionario_id = request.args.get("funcionario_id", type=int)
    if funcionario_id is None and funcionarios:
        funcionario_id = funcionarios[0]["id"]

    data_ref = request.args.get("data", hoje)
    if not data_valida(data_ref):
        data_ref = hoje

    erro = request.args.get("erro")
    sucesso = request.args.get("ok") == "1"

    registros = []
    funcionario_nome = None
    saldo = None

    if funcionario_id:
        funcionario = obter_funcionario(funcionario_id)
        if funcionario and int(funcionario["is_admin"]) == 0:
            funcionario_nome = funcionario["nome"]

            conn = conectar()
            c = conn.cursor()
            c.execute(
                """
                SELECT id, hora, tipo FROM registros
                WHERE funcionario_id=? AND data=?
                ORDER BY hora, id
                """,
                (funcionario_id, data_ref),
            )
            registros = c.fetchall()
            conn.close()

            horas = [r["hora"] for r in registros]
            saldo_min = calcular_minutos(horas) - get_carga(funcionario_id)
            saldo = minutos_para_hhmm(saldo_min)

    return render_template(
        "admin_ajustes.html",
        funcionarios=funcionarios,
        funcionario_id=funcionario_id,
        funcionario_nome=funcionario_nome,
        data=data_ref,
        registros=registros,
        saldo=saldo,
        erro=erro,
        sucesso=sucesso,
    )


@app.route("/admin/exportar_excel")
def admin_exportar_excel():
    if not exigir_admin():
        return redirect("/")

    mes = request.args.get("mes") or mes_atual()
    funcionario_id = request.args.get("funcionario_id", type=int)

    conn = conectar()
    c = conn.cursor()

    if funcionario_id:
        c.execute("SELECT id, nome FROM funcionarios WHERE id=?", (funcionario_id,))
        funcionarios = c.fetchall()
    else:
        c.execute("SELECT id, nome FROM funcionarios WHERE is_admin=0 ORDER BY nome")
        funcionarios = c.fetchall()

    conn.close()

    wb = Workbook()
    ws = wb.active
    ws.title = "Relatorio"

    ws.append(
        [
            "Funcionario",
            "Data",
            "Entrada",
            "Saida Almoco (opcional)",
            "Volta Almoco",
            "Saida Final",
            "Horas Trabalhadas",
            "Saldo",
        ]
    )

    for func in funcionarios:
        rel, _ = dados_relatorio_funcionario(func["id"], mes)

        if not rel:
            ws.append([func["nome"], "-", "-", "-", "-", "-", "00:00", "00:00"])
            continue

        for item in rel:
            ws.append(
                [
                    func["nome"],
                    item["data"],
                    item["entrada"] or "-",
                    item["saida_almoco"] or "-",
                    item["volta_almoco"] or "-",
                    item["saida_final"] or "-",
                    item["trabalhado"],
                    item["saldo"],
                ]
            )

    conteudo = BytesIO()
    wb.save(conteudo)
    conteudo.seek(0)

    nome_arquivo = f"relatorio_ponto_{mes}.xlsx"
    return send_file(
        conteudo,
        as_attachment=True,
        download_name=nome_arquivo,
        mimetype="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )


# ------------------------
# SEED
# ------------------------

@app.route("/seed")
def seed():
    conn = conectar()
    c = conn.cursor()

    def criar(nome, senha, is_admin=0):
        senha_hash = generate_password_hash(senha)
        c.execute(
            """
            INSERT INTO funcionarios (nome, senha_hash, carga_diaria_min, is_admin)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(nome) DO UPDATE SET
                senha_hash=excluded.senha_hash,
                carga_diaria_min=excluded.carga_diaria_min,
                is_admin=excluded.is_admin
            """,
            (nome, senha_hash, CARGA_DIARIA_MIN, is_admin),
        )

    criar("Admin", "admin123", 1)
    criar("Funcionario", "123", 0)

    conn.commit()
    conn.close()

    return "Usuarios de teste criados/atualizados."


# ------------------------

criar_banco()

if __name__ == "__main__":
    app.run(debug=True)
