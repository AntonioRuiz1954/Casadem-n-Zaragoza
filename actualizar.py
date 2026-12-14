"""Pone al día los partidos de la web (index.html) leyendo la FEB, la ACB y la FIBA.

Hace lo mismo que la macro del Excel: en los partidos sin resultado escribe el
resultado si ya se ha jugado, cambia la fecha o la hora si la web oficial trae
otra, y pone el puesto en la clasificación (Liga Endesa y ACB).

Lo lanza GitHub cada día (.github/workflows/actualizar.yml). A mano:
    python3 actualizar.py            (cambia index.html)
    python3 actualizar.py --prueba   (solo dice lo que cambiaría)
"""
import datetime as dt
import html as htmlmod
import json
import re
import sys
import unicodedata
import urllib.request
from zoneinfo import ZoneInfo

URL_FEB = "https://www.feb.es/competiciones/calendario/lfendesa/4/2026"
URL_FEB_CLASIF = "https://www.feb.es/lfendesa/clasificacion.aspx"
URL_ACB = "https://acb.com/es/liga/equipos/casademont-zaragoza-16/partidos"
URL_ACB_CLASIF = "https://acb.com/es/liga/clasificacion"
URL_FIBA = "https://www.fiba.basketball/en/events/euroleague-women-26-27/games"
EQUIPO = "CASADEMONT"
HORAS_PARTIDO = 2.5
FICHERO = "index.html"
MADRID = ZoneInfo("Europe/Madrid")
INI, FIN = '<script type="application/json" id="datos">', "</script>"

avisos, cambios = [], []


def descargar(url):
    req = urllib.request.Request(url, headers={
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36",
        "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
        "Accept-Language": "es-ES,es;q=0.9,en;q=0.8",
        "Cache-Control": "no-cache"})
    with urllib.request.urlopen(req, timeout=40) as r:
        tipo = r.headers.get_content_charset() or "utf-8"
        return r.read().decode(tipo, errors="replace")


def normalizar(s):
    s = unicodedata.normalize("NFKD", s or "").encode("ascii", "ignore").decode().upper()
    return re.sub(r"[^A-Z0-9]", "", s)


def mismo_equipo(a, b):
    a, b = normalizar(a), normalizar(b)
    if not a or not b:
        return False
    return a == b or (len(a) >= 5 and len(b) >= 5 and (a in b or b in a))


def texto(s):
    s = re.sub(r"\\u([0-9a-fA-F]{4})", lambda m: chr(int(m.group(1), 16)), s)
    s = re.sub(r"<[^>]+>", " ", s)
    return re.sub(r"\s+", " ", htmlmod.unescape(s)).strip()


def utc_a_espana(iso):
    d = dt.datetime.fromisoformat(iso.replace("Z", "+00:00"))
    if d.tzinfo is None:
        d = d.replace(tzinfo=dt.timezone.utc)
    return d.astimezone(MADRID)


# Cada partido leído: dict(l, v, pl, pv, fecha (datetime España o None), conhora, jugado)

def leer_feb(h):
    res = []
    for fila in re.split(r"<tr", h)[1:]:
        if "Hyperlink1" not in fila or "Hyperlink2" not in fila:
            continue
        l = texto(re.search(r"Hyperlink1[^>]*>(.*?)</a>", fila, re.S).group(1))
        v = texto(re.search(r"Hyperlink2[^>]*>(.*?)</a>", fila, re.S).group(1))
        pl = pv = None
        m = re.search(r'class="resultado"[^>]*>(.*?)</td>', fila, re.S)
        if m:
            x = re.fullmatch(r"(\d+)-(\d+)", texto(m.group(1)).replace(" ", ""))
            if x:
                pl, pv = int(x.group(1)), int(x.group(2))
        fecha, conhora = None, False
        m = re.search(r'class="fecha"[^>]*>(.*?)</td>', fila, re.S)
        if m:
            t = texto(m.group(1))
            f = re.search(r"(\d{2})/(\d{2})/(\d{4})", t)
            hh = re.search(r"\b(\d{2}):(\d{2})\b", t)
            if f:
                fecha = dt.datetime(int(f.group(3)), int(f.group(2)), int(f.group(1)), tzinfo=MADRID)
                if hh and (int(hh.group(1)) or int(hh.group(2))):
                    fecha = fecha.replace(hour=int(hh.group(1)), minute=int(hh.group(2)))
                    conhora = True
        if l and v:
            res.append(dict(l=l, v=v, pl=pl, pv=pv, fecha=fecha, conhora=conhora, jugado=pl is not None))
    return res


def puesto_feb(h):
    for trozo in h.split('class="posicion"')[1:]:
        if EQUIPO in normalizar(texto(trozo[:3000])):
            m = re.match(r"[^>]*>\s*(\d+)", trozo)
            return int(m.group(1)) if m else None
    return None


def leer_acb(h):
    marca = "partidosTable__jornadaCell"
    filas, fechas = [], {}
    trozos = h.split(marca)[1:]
    for seg in trozos:
        if seg.startswith('">'):
            jor = re.match(r'">\s*\D*(\d+)', seg)
            nombres = re.findall(r'longFormatTeamName">([^<]*)<', seg)[:2]
            pts = []
            for m in re.finditer(r'partidosTable__score[^>]*>([^<]*)<', seg):
                pts.append(m.group(1).strip())
                if len(pts) == 2:
                    break
            if jor and len(nombres) == 2:
                p = [int(x) if x.isdigit() else None for x in (pts + ["", ""])[:2]]
                filas.append((jor.group(1), texto(nombres[0]), texto(nombres[1]), p[0], p[1]))
        else:
            s = seg.replace('\\"', '"')
            jor = re.search(r'children":\[\D*?(\d+)', s)
            iso = re.search(r'"dateString":"([^"]+)"', s)
            if jor and iso and jor.group(1) not in fechas:
                sinf = re.search(r'"isUnscheduled":(true|false)', s)
                fechas[jor.group(1)] = (iso.group(1), bool(sinf and sinf.group(1) == "true"))
    res = []
    for jor, l, v, pl, pv in filas:
        fecha, conhora = None, False
        if jor in fechas and not fechas[jor][1]:
            fecha, conhora = utc_a_espana(fechas[jor][0]), True
        res.append(dict(l=l, v=v, pl=pl, pv=pv, fecha=fecha, conhora=conhora, jugado=pl is not None and pv is not None))
    return res


def puesto_acb(h):
    n = 0
    for m in re.finditer(r'standingsTableRow__teamNameFull">([^<]*)<', h):
        nombre = texto(m.group(1))
        if nombre:
            n += 1
            if EQUIPO in normalizar(nombre):
                return n
    return None


def leer_fiba(h):
    s = h.replace('\\"', '"')
    p = s.find('"games":[')
    if p < 0:
        return []
    res = []
    for seg in s[p:].split('{"gameId":')[1:]:
        def campo(pat, donde=seg):
            m = re.search(pat, donde)
            return m.group(1) if m else ""
        ka, kb = seg.find('"teamA":{'), seg.find('"teamB":{')
        l = texto(campo(r'"officialName":"([^"]*)"', seg[ka:])) if ka >= 0 else ""
        v = texto(campo(r'"officialName":"([^"]*)"', seg[kb:])) if kb >= 0 else ""
        if EQUIPO not in normalizar(l + v):
            continue
        a, b = campo(r'"teamAScore":(\d+)'), campo(r'"teamBScore":(\d+)')
        iso = campo(r'"gameDateTimeUTC":"([^"]+)"')
        conhora = campo(r'"hasTimeGameDateTime":(true|false)') == "true"
        jugado = campo(r'"gameResultStatusCode":"([^"]*)"') == "VALID"
        pl = int(a) if jugado and a else None
        pv = int(b) if jugado and b else None
        fecha = utc_a_espana(iso) if iso else None
        res.append(dict(l=l, v=v, pl=pl, pv=pv, fecha=fecha, conhora=conhora, jugado=jugado))
    return res


def buscar(lista, l, v, fecha):
    mejor, md = None, 1e30
    for p in lista:
        if mismo_equipo(p["l"], l) and mismo_equipo(p["v"], v):
            d = abs((p["fecha"].date() - fecha).days) if p["fecha"] else 30
            if p["pl"] is not None:
                d -= 0.5
            if d < md and d <= 60:
                mejor, md = p, d
    return mejor


def procesar(partidos, comp, url, lector, url_clasif, lector_puesto, nombre):
    mios = [m for m in partidos if m["c"] == comp and m.get("l") and not m.get("r")]
    if not mios:
        return
    try:
        lista = lector(descargar(url))
    except Exception as e:
        avisos.append(f"{nombre}: no he podido leer la web ({e}).")
        return
    print(f"{nombre}: {len(lista)} partidos del Casademont leídos en la web.")
    if not lista:
        avisos.append(f"{nombre}: la web ha cambiado y no encuentro los partidos.")
        return
    if "--prueba" in sys.argv:  # comprobar que se leen bien los resultados y el puesto
        for m in partidos:
            if m["c"] == comp and m.get("r"):
                p = buscar(lista, m["l"], m["v"], dt.date.fromisoformat(m["f"]))
                web = f'{p["pl"]} - {p["pv"]}' if p else "no encontrado"
                print(f'  comprobación {nombre} {m["j"]}: web {web} / nuestra {m["r"]}{"" if web == m["r"] else "  <-- DISTINTO"}')
    ahora = dt.datetime.now(MADRID)
    nuevos = []
    for m in mios:
        f = dt.date.fromisoformat(m["f"])
        p = buscar(lista, m["l"], m["v"], f)
        if not p:
            print(f'  {nombre} {m["j"]}: no lo encuentro en la web ({m["l"]} - {m["v"]})')
            continue
        if "--prueba" in sys.argv:
            print(f'  {nombre} {m["j"]}: web {p["l"]} - {p["v"]} {p["fecha"]:%d/%m %H:%M} hora={p["conhora"]} jugado={p["jugado"]}' if p["fecha"] else f'  {nombre} {m["j"]}: web sin fecha')
        if m.get("h"):
            hh, mi = map(int, m["h"].split(":"))
            ini = dt.datetime(f.year, f.month, f.day, hh, mi, tzinfo=MADRID)
        else:
            ini = dt.datetime(f.year, f.month, f.day, 12, tzinfo=MADRID)
        if p["fecha"] and p["conhora"]:
            ini = p["fecha"]
        if p["jugado"] and p["pl"] is not None and p["pv"] is not None and ahora >= ini + dt.timedelta(hours=HORAS_PARTIDO):
            m["r"] = f'{p["pl"]} - {p["pv"]}'
            nuevos.append(m)
            cambios.append(f'{nombre} {m["j"]}: {m["l"]} {m["r"]} {m["v"]}')
        elif p["fecha"] and not p["jugado"]:
            nf = p["fecha"].date().isoformat()
            nh = p["fecha"].strftime("%H:%M") if p["conhora"] else m.get("h")
            if nf != m["f"] or nh != m.get("h"):
                cambios.append(f'{nombre} {m["j"]}: {m["f"]} {m.get("h")} -> {nf} {nh}')
                m["f"], m["h"] = nf, nh
    # Puesto: se pone en los partidos nuevos y se corrige en el último jugado
    # (la clasificación puede moverse cuando juegan los demás equipos)
    jugados = sorted((m for m in partidos if m["c"] == comp and m.get("r")), key=lambda m: (m["f"], m.get("h") or ""))
    if lector_puesto and jugados:
        try:
            pos = lector_puesto(descargar(url_clasif))
        except Exception as e:
            pos = 0
            avisos.append(f"{nombre}: no he podido leer la clasificación ({e}).")
        if pos:
            for m in nuevos + [jugados[-1]]:
                if m.get("pos") != pos:
                    cambios.append(f'{nombre} {m["j"]}: puesto {m.get("pos")} -> {pos}')
                    m["pos"] = pos
        elif pos is None:
            avisos.append(f"{nombre}: no encuentro al Casademont en la clasificación.")


def main():
    prueba = "--prueba" in sys.argv
    pagina = open(FICHERO, encoding="utf-8").read()
    i = pagina.index(INI) + len(INI)
    j = pagina.index(FIN, i)
    datos = json.loads(pagina[i:j])
    P = datos["partidos"]
    procesar(P, "lf", URL_FEB, leer_feb, URL_FEB_CLASIF, puesto_feb, "Liga Endesa")
    procesar(P, "acb", URL_ACB, leer_acb, URL_ACB_CLASIF, puesto_acb, "ACB")
    procesar(P, "eu", URL_FIBA, leer_fiba, None, None, "Euroliga")
    for a in avisos:
        print("AVISO:", a)
    for c in cambios:
        print("CAMBIO:", c)
    if not cambios:
        print("Sin cambios.")
        return
    if prueba:
        print("(Prueba: no se guarda nada.)")
        return
    datos["actualizado"] = dt.datetime.now(MADRID).date().isoformat()
    txt = json.dumps(datos, ensure_ascii=False, separators=(",", ":"))
    txt = txt.replace('},{"c"', '},\n{"c"').replace('},{"f"', '},\n{"f"').replace("<", "\\u003c")
    open(FICHERO, "w", encoding="utf-8").write(pagina[:i] + "\n" + txt + "\n" + pagina[j:])


if __name__ == "__main__":
    main()
