from datetime import datetime

from flask import redirect, render_template, request, session
from werkzeug.security import check_password_hash, generate_password_hash

from database import conectar, get_carga, registros_do_dia
from utils import calcular_minutos, mes_atual, minutos_para_hhmm


def saldo_dia(funcionario_id, data):
    horas = registros_do_dia(funcionario_id, data)
    trabalhado = calcular_minutos(horas)
    return trabalhado - get_carga(funcionario_id)


def init_routes(app):
    @app.route("/", methods=["GET", "POST"])
    def login():
        if request.method == "POST":
            nome = request.form["nome"]
            senha = request.form["senha"]

            conn = conectar()
            c = conn.cursor()
            c.execute("SELECT id, senha_hash FROM funcionarios WHERE nome=?", (nome,))
            user = c.fetchone()
            conn.close()

            if user and check_password_hash(user[1], senha):
                session["user_id"] = user[0]
                session["nome"] = nome
                return redirect("/dashboard")

        return render_template("login.html")

    @app.route("/logout")
    def logout():
        session.clear()
        return redirect("/")

    @app.route("/dashboard")
    def dashboard():
        if "user_id" not in session:
            return redirect("/")

        hoje = datetime.now().strftime("%Y-%m-%d")
        horas = registros_do_dia(session["user_id"], hoje)
        minutos = calcular_minutos(horas)
        saldo = saldo_dia(session["user_id"], hoje)

        return render_template(
            "dashboard.html",
            nome=session["nome"],
            hoje=hoje,
            registros=horas,
            trabalhado=minutos_para_hhmm(minutos),
            saldo=minutos_para_hhmm(saldo),
        )

    @app.route("/bater_ponto")
    def bater_ponto():
        if "user_id" not in session:
            return redirect("/")

        agora = datetime.now()
        data = agora.strftime("%Y-%m-%d")
        hora = agora.strftime("%H:%M:%S")

        conn = conectar()
        c = conn.cursor()

        c.execute(
            """
        SELECT hora FROM registros
        WHERE funcionario_id=? AND data=?
        ORDER BY hora DESC
        LIMIT 1
    """,
            (session["user_id"], data),
        )

        ultimo = c.fetchone()

        if ultimo:
            ultimo_horario = datetime.strptime(ultimo[0], "%H:%M:%S")
            diferenca = (agora - ultimo_horario).seconds

            if diferenca < 30:
                conn.close()
                return "Espere pelo menos 30 segundos para registrar novamente."

        c.execute(
            """
        SELECT COUNT(*) FROM registros
        WHERE funcionario_id=? AND data=?
    """,
            (session["user_id"], data),
        )

        qtd = c.fetchone()[0]

        if qtd >= 4:
            conn.close()
            return "Limite diário de 4 registros atingido."

        tipo = qtd + 1

        c.execute(
            """
        INSERT INTO registros (funcionario_id, data, hora, tipo)
        VALUES (?, ?, ?, ?)
    """,
            (session["user_id"], data, hora, tipo),
        )

        conn.commit()
        conn.close()

        return redirect("/dashboard")

    @app.route("/relatorio")
    def relatorio():
        if "user_id" not in session:
            return redirect("/")

        mes = request.args.get("mes") or mes_atual()

        conn = conectar()
        c = conn.cursor()
        c.execute(
            """
        SELECT DISTINCT data FROM registros
        WHERE funcionario_id=? AND substr(data,1,7)=?
        ORDER BY data
    """,
            (session["user_id"], mes),
        )

        datas = [r[0] for r in c.fetchall()]
        conn.close()

        rel = []
        banco_total = 0

        for d in datas:
            horas = registros_do_dia(session["user_id"], d)
            minutos = calcular_minutos(horas)
            saldo = minutos - get_carga(session["user_id"])
            banco_total += saldo

            rel.append(
                {
                    "data": d,
                    "horas": horas,
                    "trabalhado": minutos_para_hhmm(minutos),
                    "saldo": minutos_para_hhmm(saldo),
                }
            )

        return render_template(
            "relatorio.html",
            mes=mes,
            relatorio=rel,
            banco=minutos_para_hhmm(banco_total),
        )

    @app.route("/seed")
    def seed():
        conn = conectar()
        c = conn.cursor()

        def criar(nome, senha):
            senha_hash = generate_password_hash(senha)
            try:
                c.execute(
                    "INSERT INTO funcionarios (nome, senha_hash) VALUES (?,?)",
                    (nome, senha_hash),
                )
            except Exception:
                pass

        criar("Admin", "admin123")
        criar("Funcionario", "123")

        conn.commit()
        conn.close()

        return "Usuários criados!"
