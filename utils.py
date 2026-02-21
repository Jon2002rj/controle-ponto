from datetime import date, datetime


CARGA_DIARIA_MIN = 420  # 7 horas


def minutos_para_hhmm(minutos):
    sinal = "-" if minutos < 0 else ""
    minutos = abs(minutos)
    horas = minutos // 60
    mins = minutos % 60
    return f"{sinal}{horas:02d}:{mins:02d}"


def mes_atual():
    hoje = date.today()
    return f"{hoje.year:04d}-{hoje.month:02d}"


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
