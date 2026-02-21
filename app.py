from flask import Flask

from database import criar_banco
from routes import init_routes

app = Flask(__name__)
app.secret_key = "troque_essa_chave_em_producao"

init_routes(app)

if __name__ == "__main__":
    criar_banco()
    app.run(debug=True)
