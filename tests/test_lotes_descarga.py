"""Bajar todo un lote junto: un ZIP con un archivo por dirección y un CSV con los registros.

Lo que se cuida: los nombres de archivo (dos direcciones no pueden pisarse ni salirse de la
carpeta), que el índice cuente todo —lo que salió bien y lo que no—, y que el CSV no meta
fórmulas en la planilla de quien lo abre.
"""
from __future__ import annotations

import asyncio
import csv
import io
import json
import zipfile

import pytest

from app.lotes_descarga import armar_csv, escribir_zip, nombre_archivo
from app.models import JobStatus
from app.security import auth

# --------------------------------------------------------------------------- los nombres


@pytest.mark.parametrize("n,url,ext,esperado", [
    (1, "https://ejemplo.com/", "md", "001-ejemplo.com.md"),
    (2, "https://www.ejemplo.com/blog/una-nota", "md", "002-www.ejemplo.com-blog-una-nota.md"),
    (37, "https://ejemplo.com/a/b/?page=2&x=1", "json", "037-ejemplo.com-a-b-page-2-x-1.json"),
    (5, "https://ejemplo.com/%C3%91and%C3%BA%20y%20caf%C3%A9.html", "txt",
     "005-ejemplo.com-Nandu-y-cafe.html.txt"),
])
def test_el_nombre_sale_de_la_direccion(n, url, ext, esperado):
    assert nombre_archivo(n, url, ext, set()) == esperado


@pytest.mark.parametrize("url", ["https://ejemplo.com/../../etc/passwd", "https://ejemplo.com/a\\b\\..\\c",
                                 "https://ejemplo.com/%2e%2e/%2e%2e/x", "https://ejemplo.com/con:dos*puntos?<>|",
                                 "https://ejemplo.com/a..b/c...d", "https://ejemplo.com/" + "muy-largo-" * 60])
def test_el_nombre_no_se_sale_de_la_carpeta_ni_trae_caracteres_raros(url):
    nombre = nombre_archivo(1, url, "md", set())
    assert "/" not in nombre and "\\" not in nombre and ".." not in nombre
    assert all(c.isalnum() or c in "-._" for c in nombre) and nombre.isascii()
    assert len(nombre) <= 120 and nombre.startswith("001-") and nombre.endswith(".md")


def test_el_nombre_no_lleva_el_usuario_ni_la_clave_de_la_direccion():
    nombre = nombre_archivo(3, "https://ana:secreto@ejemplo.com:8443/informe", "md", set())
    assert nombre == "003-ejemplo.com-8443-informe.md"


def test_dos_direcciones_no_se_pisan():
    usados: set[str] = set()
    a = nombre_archivo(1, "https://ejemplo.com/a?x=1", "md", usados)
    b = nombre_archivo(1, "https://ejemplo.com/a/x/1", "md", usados)
    assert a != b and usados == {a, b}


# --------------------------------------------------------------------------- el zip
def _lote(*filas, formato="markdown") -> dict:
    return {"id": "a" * 32, "opciones": {"output_format": formato},
            "filas": [{"job_id": f"j{i}", "url": url, "estado": estado, "error": error, "tier": 1, "bytes": 0}
                      for i, (url, estado, error) in enumerate(filas, 1)]}


def _zip(lote, sobres: dict) -> zipfile.ZipFile:
    destino = io.BytesIO()
    escribir_zip(destino, lote, sobres.get)
    destino.seek(0)
    return zipfile.ZipFile(destino)


def _indice(z: zipfile.ZipFile) -> list[dict]:
    return list(csv.DictReader(io.StringIO(z.read("indice.csv").decode("utf-8-sig"))))


def test_un_archivo_por_direccion_terminada_y_un_indice_con_todas():
    lote = _lote(("https://ejemplo.com/a", "ok", None), ("https://ejemplo.com/b", "error", "no respondió"),
                 ("https://ejemplo.com/c", "corriendo", None), ("https://ejemplo.com/d", "espera", None),
                 ("https://ejemplo.com/e", "ok", None))
    z = _zip(lote, {"j1": {"content_md": "# A", "output_format": "markdown"},
                    "j5": {"content_md": "# E", "output_format": "markdown"}})
    assert sorted(z.namelist()) == ["001-ejemplo.com-a.md", "005-ejemplo.com-e.md", "indice.csv"]
    assert z.read("001-ejemplo.com-a.md").decode("utf-8") == "# A"
    filas = _indice(z)
    assert [f["direccion"] for f in filas] == [f"https://ejemplo.com/{x}" for x in "abcde"]
    assert [f["estado"] for f in filas] == ["ok", "error", "corriendo", "espera", "ok"]
    assert [f["archivo"] for f in filas] == ["001-ejemplo.com-a.md", "", "", "", "005-ejemplo.com-e.md"]
    assert filas[1]["error"] == "no respondió" and [f["n"] for f in filas] == list("12345")


def test_sin_nada_terminado_el_zip_trae_solo_el_indice():
    z = _zip(_lote(("https://ejemplo.com/a", "espera", None)), {})
    assert z.namelist() == ["indice.csv"] and len(_indice(z)) == 1


def test_un_lote_de_uno():
    z = _zip(_lote(("https://ejemplo.com/a", "ok", None)), {"j1": {"content_md": "hola"}})
    assert sorted(z.namelist()) == ["001-ejemplo.com-a.md", "indice.csv"]


def test_la_salida_json_va_como_json_y_llms_como_texto():
    lote = _lote(("https://ejemplo.com/a", "ok", None), formato="json")
    z = _zip(lote, {"j1": {"content_md": "# A", "content_json": {"titulo": "A", "ñ": "sí"}}})
    assert json.loads(z.read("001-ejemplo.com-a.json").decode("utf-8")) == {"titulo": "A", "ñ": "sí"}
    lote = _lote(("https://ejemplo.com/a", "ok", None), formato="llms_txt")
    z = _zip(lote, {"j1": {"content_md": "# A"}})
    assert z.read("001-ejemplo.com-a.txt").decode("utf-8") == "# A"


def test_json_pedido_pero_sin_json_cae_al_texto():
    lote = _lote(("https://ejemplo.com/a", "ok", None), formato="json")
    z = _zip(lote, {"j1": {"content_md": "# A", "content_json": None}})
    assert z.read("001-ejemplo.com-a.md").decode("utf-8") == "# A"


def test_uno_que_ya_vencio_va_al_indice_como_vencido():
    lote = _lote(("https://ejemplo.com/a", "ok", None), ("https://ejemplo.com/b", "ok", None))
    z = _zip(lote, {"j2": {"content_md": "# B"}})
    assert sorted(z.namelist()) == ["002-ejemplo.com-b.md", "indice.csv"]
    assert [(f["estado"], f["archivo"]) for f in _indice(z)] == [("vencido", ""), ("ok", "002-ejemplo.com-b.md")]


def test_uno_que_termino_bien_pero_vacio_no_deja_un_archivo_vacio():
    lote = _lote(("https://ejemplo.com/a", "ok", None))
    z = _zip(lote, {"j1": {"content_md": "", "content_json": None}})
    assert z.namelist() == ["indice.csv"] and _indice(z)[0]["estado"] == "ok"


def test_el_indice_no_mete_formulas_en_la_planilla():
    lote = _lote(("https://ejemplo.com/a", "error", "=HYPERLINK(\"http://malo\")"),
                 ("https://ejemplo.com/b", "error", "+1+1"), ("https://ejemplo.com/c", "error", "@SUM(A1)"),
                 ("https://ejemplo.com/d", "error", "-2"), ("https://ejemplo.com/e", "error", "\tcmd"))
    for fila in _indice(_zip(lote, {})):
        assert fila["error"].startswith("'"), fila


# --------------------------------------------------------------------------- el csv de registros
def _csv(lote, sobres) -> list[dict] | None:
    crudo = armar_csv(lote, sobres.get)
    if crudo is None:
        return None
    return list(csv.DictReader(io.StringIO(crudo.decode("utf-8-sig"))))


def test_el_csv_junta_los_registros_de_todos_con_su_origen():
    lote = _lote(("https://ejemplo.com/a", "ok", None), ("https://ejemplo.com/b", "ok", None),
                 ("https://ejemplo.com/c", "error", "x"))
    filas = _csv(lote, {
        "j1": {"meta": {"records": [{"nombre": "Uno", "precio": 10}, {"nombre": "Dos", "precio": 20}]}},
        "j2": {"meta": {"records": [{"nombre": "Tres", "stock": True}]}}})
    assert filas == [
        {"origen": "https://ejemplo.com/a", "nombre": "Uno", "precio": "10", "stock": ""},
        {"origen": "https://ejemplo.com/a", "nombre": "Dos", "precio": "20", "stock": ""},
        {"origen": "https://ejemplo.com/b", "nombre": "Tres", "precio": "", "stock": "True"}]


def test_al_csv_va_solo_lo_que_termino_bien():
    lote = _lote(("https://ejemplo.com/a", "ok", None), ("https://ejemplo.com/b", "error", "se cortó"))
    filas = _csv(lote, {"j1": {"meta": {"records": [{"x": 1}]}}, "j2": {"meta": {"records": [{"x": 2}]}}})
    assert [f["x"] for f in filas] == ["1"]


def test_sin_registros_no_hay_csv():
    lote = _lote(("https://ejemplo.com/a", "ok", None), ("https://ejemplo.com/b", "espera", None))
    assert armar_csv(lote, {"j1": {"content_md": "# A", "meta": {}}}.get) is None
    assert armar_csv(lote, {"j1": {"meta": {"records": []}}}.get) is None
    assert armar_csv(_lote(), {}.get) is None


def test_un_registro_con_listas_u_objetos_los_escribe_como_json():
    lote = _lote(("https://ejemplo.com/a", "ok", None))
    (fila,) = _csv(lote, {"j1": {"meta": {"records": [{"tags": ["a", "b"], "autor": {"n": "x"}, "v": None}]}}})
    assert json.loads(fila["tags"]) == ["a", "b"] and json.loads(fila["autor"]) == {"n": "x"}
    assert fila["v"] == ""


def test_un_registro_que_no_es_un_objeto_va_en_una_columna_valor():
    lote = _lote(("https://ejemplo.com/a", "ok", None))
    assert _csv(lote, {"j1": {"meta": {"records": ["suelto", 7]}}}) == [
        {"origen": "https://ejemplo.com/a", "valor": "suelto"},
        {"origen": "https://ejemplo.com/a", "valor": "7"}]


def test_una_columna_llamada_origen_no_pisa_la_direccion():
    lote = _lote(("https://ejemplo.com/a", "ok", None))
    (fila,) = _csv(lote, {"j1": {"meta": {"records": [{"origen": "otra cosa", "x": 1}]}}})
    assert fila["origen"] == "https://ejemplo.com/a" and fila["origen_2"] == "otra cosa"


def test_el_csv_no_mete_formulas_en_la_planilla():
    lote = _lote(("https://ejemplo.com/a", "ok", None))
    (fila,) = _csv(lote, {"j1": {"meta": {"records": [{"a": "=1+1", "b": "@x", "c": "normal", "d": -5}]}}})
    assert fila["a"] == "'=1+1" and fila["b"] == "'@x" and fila["c"] == "normal"
    assert fila["d"] == "-5"                               # un número de verdad no se toca


def test_los_encabezados_del_csv_tampoco_son_formulas():
    """Los nombres de las columnas salen del sitio scrapeado, igual que los valores."""
    lote = _lote(("https://ejemplo.com/a", "ok", None))
    registro = {'=HYPERLINK("http://malo")': "x", "+1": "y", "@z": "w", "normal": "z"}
    (fila,) = _csv(lote, {"j1": {"meta": {"records": [registro]}}})
    assert list(fila) == ["origen", '\'=HYPERLINK("http://malo")', "'+1", "'@z", "normal"]
    assert fila["'+1"] == "y" and fila["normal"] == "z"


# --------------------------------------------------------------------------- por la API
@pytest.fixture
def cerrado(monkeypatch):
    monkeypatch.setattr(auth, "_PASSWORDS", {"dios": "zeus", "angel": "gabriel", "humano": "eva"})
    monkeypatch.setattr(auth, "API_TOKEN", None)
    monkeypatch.delenv("FISHERBOY_OPEN_GOD", raising=False)
    monkeypatch.delenv("HUMAN_OPEN", raising=False)


@pytest.fixture
def c(client_factory, cerrado, tmp_path):
    return client_factory(DATA_DIR=str(tmp_path), COOKIE_SECURE="0", LOTE_TANDA="5")


ANA = {"rol": "angel", "sub": "u-ana"}
BETO = {"rol": "angel", "sub": "u-beto"}
ZEUS = {"rol": "dios", "sub": "u-zeus"}


def _como(cliente, quien):
    cliente.cookies.clear()
    if quien:
        cliente.cookies.set(auth.COOKIE_NAME, auth.make_token(quien["rol"], sub=quien["sub"]))
    return cliente


def _lote_hecho(cliente, cola, n=3, records=False, **opciones) -> tuple[str, list[str]]:
    d = cliente.post("/api/lotes", json={"urls": [f"https://ejemplo.com/p{i}" for i in range(n)],
                                         **opciones}).json()
    ids = [f["job_id"] for f in cliente.get("/api/lotes/" + d["lote_id"]).json()["filas"]]
    for i, job_id in enumerate(ids):
        cola._r.lrem("fisherboy:queue", 0, job_id)
        s = cola.get(job_id)
        s.status, s.content_md, s.tier_usado = JobStatus.OK, f"# Página {i}", 1
        if records:
            s.meta["records"] = [{"n": i, "titulo": f"Item {i}"}]
        s.meta["proxy"] = "http://u:clave-secreta@8.8.8.8:1"
        cola.save(s)
    return d["lote_id"], ids


def test_bajar_el_zip_de_un_lote(c, fake_queue):
    lote_id, _ = _lote_hecho(_como(c, ANA), fake_queue)
    r = c.get(f"/api/lotes/{lote_id}/descarga?formato=zip")
    assert r.status_code == 200 and r.headers["content-type"] == "application/zip"
    assert f'filename="fisherboy-lote-{lote_id[:12]}.zip"' in r.headers["content-disposition"]
    z = zipfile.ZipFile(io.BytesIO(r.content))
    assert sorted(z.namelist()) == ["001-ejemplo.com-p0.md", "002-ejemplo.com-p1.md",
                                    "003-ejemplo.com-p2.md", "indice.csv"]
    assert z.read("002-ejemplo.com-p1.md").decode("utf-8") == "# Página 1"
    assert b"clave-secreta" not in r.content


def test_el_zip_es_el_formato_por_defecto(c, fake_queue):
    lote_id, _ = _lote_hecho(_como(c, ANA), fake_queue, n=1)
    assert c.get(f"/api/lotes/{lote_id}/descarga").headers["content-type"] == "application/zip"


def test_bajar_el_csv_de_registros(c, fake_queue):
    lote_id, _ = _lote_hecho(_como(c, ANA), fake_queue, records=True)
    r = c.get(f"/api/lotes/{lote_id}/descarga?formato=csv")
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/csv")
    assert f'filename="fisherboy-lote-{lote_id[:12]}.csv"' in r.headers["content-disposition"]
    filas = list(csv.DictReader(io.StringIO(r.content.decode("utf-8-sig"))))
    assert [f["origen"] for f in filas] == [f"https://ejemplo.com/p{i}" for i in range(3)]
    assert [f["titulo"] for f in filas] == ["Item 0", "Item 1", "Item 2"]


def _fuera_del_bucle() -> bool:
    """¿Esto corre en un hilo aparte, y no en el bucle que atiende todos los pedidos?"""
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return True
    return False


@pytest.mark.parametrize("formato,funcion", [("zip", "escribir_zip"), ("csv", "armar_csv")])
def test_armar_la_descarga_no_frena_a_los_demas_pedidos(c, fake_queue, monkeypatch, formato, funcion):
    from app.api import lotes as rutas
    donde = []
    de_verdad = getattr(rutas, funcion)

    def espiada(*a, **kw):
        donde.append(_fuera_del_bucle())
        return de_verdad(*a, **kw)

    monkeypatch.setattr(rutas, funcion, espiada)
    lote_id, _ = _lote_hecho(_como(c, ANA), fake_queue, records=True)
    assert c.get(f"/api/lotes/{lote_id}/descarga?formato={formato}").status_code == 200
    assert donde == [True]


def test_sin_registros_el_csv_es_404(c, fake_queue):
    lote_id, _ = _lote_hecho(_como(c, ANA), fake_queue)
    r = c.get(f"/api/lotes/{lote_id}/descarga?formato=csv")
    assert r.status_code == 404 and "registros" in r.json()["detail"]


def test_un_formato_que_no_existe_es_400(c, fake_queue):
    lote_id, _ = _lote_hecho(_como(c, ANA), fake_queue, n=1)
    assert c.get(f"/api/lotes/{lote_id}/descarga?formato=exe").status_code == 400


@pytest.mark.parametrize("otro", [BETO, ZEUS, None])
def test_la_descarga_del_lote_de_otro_no_existe(c, fake_queue, otro):
    lote_id, _ = _lote_hecho(_como(c, ANA), fake_queue)
    r = _como(c, otro).get(f"/api/lotes/{lote_id}/descarga")
    assert r.status_code == (401 if otro is None else 404)


def test_lo_que_vencio_en_redis_sale_del_historial(c, fake_queue):
    lote_id, ids = _lote_hecho(_como(c, ANA), fake_queue)
    for job_id in ids:
        fake_queue.avisar_terminado(job_id)
    assert len(c.get("/api/historial").json()["filas"]) == 3        # ya quedaron guardados
    c.get("/api/lotes/" + lote_id)                                   # el lote anota cómo terminaron
    fake_queue._r.delete(*(fake_queue._key(j) for j in ids[:2]))     # dos vencieron en Redis
    z = zipfile.ZipFile(io.BytesIO(c.get(f"/api/lotes/{lote_id}/descarga").content))
    assert len(z.namelist()) == 4 and z.read("001-ejemplo.com-p0.md").decode("utf-8") == "# Página 0"


def test_el_lote_dice_si_tiene_registros_para_bajar(c, fake_queue):
    con, _ = _lote_hecho(_como(c, ANA), fake_queue, records=True)
    sin, _ = _lote_hecho(c, fake_queue)
    assert c.get("/api/lotes/" + con).json()["registros"] == 3
    assert c.get("/api/lotes/" + sin).json()["registros"] == 0
