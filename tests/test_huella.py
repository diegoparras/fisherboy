"""La huella de un resultado: para saber si cambió sin guardar el contenido.

Lo que se cuida: que lo mismo dé lo mismo (aunque cambien los espacios o el orden), que un
cambio de verdad se cuente bien, que lo que la persona pidió ignorar no cuente, y que en la
huella no quede nada que se pueda leer.
"""
from __future__ import annotations

import json
import re

import pytest

from app.huella import LINEAS_MAX, REGISTROS_MAX, clave_id, comparar, huella_de

S = "clave-de-prueba"
NADA = {"primera": False, "cambio": False, "nuevos": 0, "se_fueron": 0, "cambiaron": 0,
        "campos": [], "lineas_mas": 0, "lineas_menos": 0}


def _l(texto: str, *ignorar: str) -> dict:
    return huella_de(S, texto=texto, ignorar=list(ignorar))


def _r(registros: list, *ignorar: str) -> dict:
    return huella_de(S, registros=registros, ignorar=list(ignorar))


# --------------------------------------------------------------------------- la primera vez
@pytest.mark.parametrize("antes", [None, "", {}, [], "no es una huella", {"tipo": "otra cosa"},
                                   {"tipo": "lineas"}, {"tipo": "registros", "r": []}])
def test_sin_una_huella_anterior_es_la_primera_y_no_hay_cambio(antes):
    assert comparar(antes, _l("# Precios\nPan 100")) == {**NADA, "primera": True}


# --------------------------------------------------------------------------- por líneas
def test_el_mismo_texto_no_cambio():
    assert comparar(_l("# Precios\nPan 100\nLeche 200"), _l("# Precios\nPan 100\nLeche 200")) == NADA


def test_los_espacios_y_las_lineas_vacias_no_cuentan():
    antes = _l("# Precios\nPan 100\nLeche 200")
    ahora = _l("#  Precios  \r\n\r\n\n   Pan   100\t\n\nLeche 200\n\n")
    assert comparar(antes, ahora) == NADA


def test_el_orden_de_las_lineas_no_cuenta():
    assert comparar(_l("uno\ndos\ntres"), _l("tres\nuno\ndos")) == NADA


def test_lineas_que_se_agregan_y_que_se_quitan():
    antes = _l("# Precios\nPan 100\nLeche 200")
    assert comparar(antes, _l("# Precios\nPan 100\nLeche 200\nYerba 900\nAzúcar 300")) == \
        {**NADA, "cambio": True, "lineas_mas": 2}
    assert comparar(antes, _l("# Precios\nPan 100")) == {**NADA, "cambio": True, "lineas_menos": 1}
    # Una línea que cambia es una que se fue y una que llegó.
    assert comparar(antes, _l("# Precios\nPan 120\nLeche 200")) == \
        {**NADA, "cambio": True, "lineas_mas": 1, "lineas_menos": 1}


def test_una_linea_repetida_una_vez_mas_cuenta():
    assert comparar(_l("oferta\noferta"), _l("oferta\noferta\noferta")) == \
        {**NADA, "cambio": True, "lineas_mas": 1}


def test_lo_que_se_pidio_ignorar_no_cuenta():
    antes = _l("# Precios\nActualizado: 10:31\nPan 100\nVisitas hoy: 4512", "Actualizado:", "visitas hoy")
    ahora = _l("# Precios\nActualizado: 18:02\nPan 100\nVISITAS HOY: 9000", "Actualizado:", "visitas hoy")
    assert comparar(antes, ahora) == NADA
    # Sin pedirlo, sí cuenta.
    assert comparar(_l("Actualizado: 10:31"), _l("Actualizado: 18:02"))["cambio"] is True


def test_un_texto_vacio_para_ignorar_no_ignora_todo():
    assert comparar(_l("Pan 100", "", "   "), _l("Pan 120", "", "   "))["cambio"] is True


def test_sin_texto_la_huella_esta_vacia():
    assert huella_de(S, texto=None) == huella_de(S, texto="") == huella_de(S, texto="\n  \n")
    assert comparar(_l(""), _l("apareció algo")) == {**NADA, "cambio": True, "lineas_mas": 1}


# --------------------------------------------------------------------------- por registros
PAN = {"title": "Pan", "price": 100, "url": "https://tienda.test/pan"}
LECHE = {"title": "Leche", "price": 200, "url": "https://tienda.test/leche"}
YERBA = {"title": "Yerba", "price": 900, "url": "https://tienda.test/yerba"}


def test_los_mismos_registros_en_otro_orden_no_cambiaron():
    assert comparar(_r([PAN, LECHE, YERBA]), _r([YERBA, PAN, LECHE])) == NADA


def test_se_sabe_cuales_son_nuevos_cuales_se_fueron_y_cuales_cambiaron():
    antes = _r([PAN, LECHE])
    ahora = _r([{**PAN, "price": 120}, YERBA])
    assert comparar(antes, ahora) == {**NADA, "cambio": True, "nuevos": 1, "se_fueron": 1,
                                      "cambiaron": 1, "campos": ["price"]}


def test_un_campo_que_aparece_o_desaparece_es_un_cambio_de_ese_campo():
    antes = _r([PAN, LECHE])
    ahora = _r([{**PAN, "stock": 3}, {"title": "Leche", "url": LECHE["url"]}])
    assert comparar(antes, ahora) == {**NADA, "cambio": True, "cambiaron": 2, "campos": ["price", "stock"]}


def test_la_clave_es_el_enlace_y_si_no_hay_el_titulo():
    # Con enlace: cambia el título y sigue siendo el mismo registro.
    con_enlace = comparar(_r([PAN]), _r([{**PAN, "title": "Pan francés"}]))
    assert (con_enlace["cambiaron"], con_enlace["campos"]) == (1, ["title"])
    # Sin enlace: la clave es el título.
    sin_enlace = comparar(_r([{"titulo": "Pan", "precio": 100}]), _r([{"titulo": "Pan", "precio": 120}]))
    assert (sin_enlace["cambiaron"], sin_enlace["campos"]) == (1, ["precio"])
    # Sin enlace ni título: cualquier cambio es uno que se fue y uno nuevo.
    sin_nada = comparar(_r([{"a": 1, "b": 2}]), _r([{"a": 1, "b": 3}]))
    assert (sin_nada["nuevos"], sin_nada["se_fueron"], sin_nada["cambiaron"]) == (1, 1, 0)


@pytest.mark.parametrize("campo", ["url", "link", "href", "permalink", "enlace"])
def test_el_enlace_puede_venir_con_varios_nombres(campo):
    antes = _r([{campo: "https://red.test/p/1", "texto": "hola"}])
    ahora = _r([{campo: "https://red.test/p/1", "texto": "hola, editado"}])
    assert comparar(antes, ahora)["cambiaron"] == 1


def test_dos_registros_con_el_mismo_enlace_no_se_pisan():
    antes = _r([PAN, {**PAN, "title": "Pan (oferta)"}])
    assert comparar(antes, _r([PAN, {**PAN, "title": "Pan (oferta)"}])) == NADA
    assert len(antes["r"]) == 2
    queda_uno = comparar(antes, _r([PAN]))
    assert (queda_uno["se_fueron"], queda_uno["cambiaron"]) == (1, 0)


def test_registros_con_la_misma_clave_en_otro_orden_no_cambiaron():
    """Dos ofertas con el mismo título (o el mismo enlace) que el sitio muestra en otro orden."""
    una, otra, tercera = ({"title": "Oferta", "price": p} for p in (100, 200, 300))
    antes = huella_de(S, registros=[una, otra, tercera])
    assert len(antes["r"]) == 3
    assert comparar(antes, huella_de(S, registros=[tercera, una, otra])) == NADA
    assert comparar(antes, huella_de(S, registros=[otra, tercera, una])) == NADA
    # Y si una de las repetidas cambia, se nota.
    cambiada = comparar(antes, huella_de(S, registros=[tercera, {"title": "Oferta", "price": 150}, otra]))
    assert cambiada["cambio"] is True and cambiada["campos"] == ["price"]


def test_lo_que_se_pidio_ignorar_tambien_vale_para_los_campos():
    antes = _r([{**PAN, "visitas": 10, "visto": "hace 2 minutos"}], "visitas", "hace ")
    ahora = _r([{**PAN, "visitas": 99, "visto": "hace 5 horas"}], "visitas", "hace ")
    assert comparar(antes, ahora) == NADA


def test_un_registro_que_no_es_un_objeto_tambien_se_compara():
    assert comparar(_r(["uno", "dos"]), _r(["dos", "uno"])) == NADA
    assert comparar(_r(["uno", "dos"]), _r(["uno", "tres"]))["cambio"] is True


def test_los_valores_anidados_se_comparan_enteros():
    antes = _r([{**PAN, "tags": ["a", "b"], "autor": {"nombre": "Ana", "id": 1}}])
    assert comparar(antes, _r([{**PAN, "autor": {"id": 1, "nombre": "Ana"}, "tags": ["a", "b"]}])) == NADA
    assert comparar(antes, _r([{**PAN, "tags": ["a", "c"], "autor": {"nombre": "Ana", "id": 1}}]))["campos"] == ["tags"]


def test_sin_registros_se_compara_el_texto():
    assert huella_de(S, texto="Pan 100", registros=[]) == huella_de(S, texto="Pan 100")
    assert huella_de(S, texto="Pan 100", registros=[PAN])["tipo"] == "registros"


def test_con_registros_y_ademas_texto_se_comparan_las_dos_cosas():
    """La araña trae registros y también el texto de cada página: un cambio en el texto no
    puede pasar sin aviso porque los registros sigan iguales."""
    antes = huella_de(S, texto="# Tienda\nAbierto de 9 a 18", registros=[PAN, LECHE])
    igual = huella_de(S, texto="Abierto de 9 a 18\n#  Tienda", registros=[LECHE, PAN])
    assert comparar(antes, igual) == NADA
    otro_horario = huella_de(S, texto="# Tienda\nAbierto de 9 a 20", registros=[PAN, LECHE])
    assert comparar(antes, otro_horario) == {**NADA, "cambio": True, "lineas_mas": 1, "lineas_menos": 1}
    los_dos = comparar(antes, huella_de(S, texto="# Tienda", registros=[PAN, {**LECHE, "price": 210}]))
    assert los_dos == {**NADA, "cambio": True, "cambiaron": 1, "campos": ["price"], "lineas_menos": 1}
    # El texto que aparece donde antes había sólo registros, y al revés, también cuenta.
    con_texto = huella_de(S, texto="un aviso", registros=[PAN])
    assert comparar(_r([PAN]), con_texto) == {**NADA, "cambio": True, "lineas_mas": 1}
    assert comparar(con_texto, _r([PAN])) == {**NADA, "cambio": True, "lineas_menos": 1}
    # Y lo que se pidió ignorar vale para las dos partes.
    assert "l" not in huella_de(S, texto="Actualizado: 10:31", registros=[PAN], ignorar=["actualizado"])


@pytest.mark.parametrize("rota", [{"tipo": "lineas", "l": [{"a": 1}]}, {"tipo": "lineas", "l": [1, 2]},
                                  {"tipo": "registros", "r": {}, "l": [["x"]]},
                                  {"tipo": "registros", "r": {}, "l": "abc"}])
def test_una_huella_guardada_que_esta_rota_no_rompe_la_comparacion(rota):
    assert comparar(rota, _l("Pan 100")) == {**NADA, "primera": True}
    assert comparar(_l("Pan 100"), rota) == NADA


def test_si_cambia_la_forma_del_resultado_es_un_cambio_sin_detalle():
    assert comparar(_l("Pan 100"), _r([PAN])) == {**NADA, "cambio": True}
    assert comparar(_r([PAN]), _l("Pan 100")) == {**NADA, "cambio": True}


# --------------------------------------------------------------------------- lo que no se ve
def test_en_la_huella_no_queda_nada_del_contenido():
    texto = "# Precios confidenciales\nPan 100 para juan@mail.com\nTeléfono 11-5555-0000"
    registros = [{"title": "Informe reservado", "price": 31337, "url": "https://tienda.test/secreto-x9"}]
    for huella in (_l(texto), _r(registros)):
        volcado = json.dumps(huella, ensure_ascii=False)
        for palabra in ("Precios", "juan", "mail", "5555", "Informe", "reservado", "31337", "secreto-x9"):
            assert palabra not in volcado
    assert all(re.fullmatch(r"[0-9a-f]{16}", r) for r in _l(texto)["l"])
    for campos in _r(registros)["r"].values():
        # El nombre del campo sí queda (hace falta para decir «cambió el precio»); el valor no.
        assert set(campos) == {"title", "price", "url"}
        assert all(re.fullmatch(r"[0-9a-f]{16}", r) for r in campos.values())


def test_la_huella_depende_de_la_clave():
    assert huella_de(S, texto="Pan 100") == huella_de(S, texto="Pan 100")
    assert huella_de(S, texto="Pan 100") != huella_de("otra-clave", texto="Pan 100")
    con_una, con_otra = huella_de(S, registros=[PAN]), huella_de("otra-clave", registros=[PAN])
    assert not set(con_una["r"]) & set(con_otra["r"])                       # ni las claves...
    campos_una, campos_otra = next(iter(con_una["r"].values())), next(iter(con_otra["r"].values()))
    assert all(campos_una[c] != campos_otra[c] for c in campos_una)         # ...ni los valores


def test_la_huella_dice_con_que_clave_se_hizo_sin_decir_la_clave():
    """Así se nota si el worker y la API no tienen la misma SECRET_KEY."""
    huella = huella_de(S, texto="Pan 100")
    assert huella["k"] == clave_id(S) == huella_de(S, registros=[PAN])["k"]
    assert re.fullmatch(r"[0-9a-f]{16}", huella["k"]) and clave_id(S) != clave_id("otra-clave")
    assert S not in json.dumps(huella)
    assert clave_id("") is None and clave_id(None) is None


def test_una_huella_hecha_con_otra_clave_no_se_compara():
    """Con otra clave todo parecería cambiado: se toma como una primera corrida, sin aviso."""
    antes, ahora = huella_de("otra-clave", texto="Pan 100"), huella_de(S, texto="Pan 100")
    assert comparar(antes, ahora) == {**NADA, "primera": True}
    con_registros = comparar(huella_de("otra-clave", registros=[PAN]), huella_de(S, registros=[PAN]))
    assert con_registros == {**NADA, "primera": True}


@pytest.mark.parametrize("secreto", ["", None])
def test_sin_clave_no_hay_huella(secreto):
    assert huella_de(secreto, texto="Pan 100") is None
    assert huella_de(secreto, registros=[PAN]) is None


def test_el_nombre_de_un_campo_enorme_se_recorta():
    campos = next(iter(_r([{"url": "https://x.test/1", "c" * 500: 1}])["r"].values()))
    assert max(len(c) for c in campos) <= 60


# --------------------------------------------------------------------------- los topes
def test_un_texto_enorme_no_hace_una_huella_enorme_y_el_final_igual_cuenta():
    lineas = [f"linea {i}" for i in range(LINEAS_MAX + 500)]
    antes = huella_de(S, texto="\n".join(lineas))
    assert len(antes["l"]) == LINEAS_MAX + 1
    assert comparar(antes, huella_de(S, texto="\n".join(lineas))) == NADA
    lineas[-1] = "otra cosa"                                 # un cambio pasado el tope
    assert comparar(antes, huella_de(S, texto="\n".join(lineas)))["cambio"] is True


def test_muchisimos_registros_no_hacen_una_huella_enorme_y_el_final_igual_cuenta():
    registros = [{"url": f"https://x.test/{i}", "n": i} for i in range(REGISTROS_MAX + 50)]
    antes = huella_de(S, registros=registros)
    assert len(antes["r"]) == REGISTROS_MAX + 1
    assert comparar(antes, huella_de(S, registros=registros)) == NADA
    registros[-1] = {"url": "https://x.test/nuevo", "n": 0}
    assert comparar(antes, huella_de(S, registros=registros))["cambio"] is True


def test_pasado_el_tope_el_orden_tampoco_cuenta():
    lineas = [f"linea {i}" for i in range(LINEAS_MAX + 500)]
    assert comparar(huella_de(S, texto="\n".join(lineas)), huella_de(S, texto="\n".join(lineas[::-1]))) == NADA
    registros = [{"url": f"https://x.test/{i}", "n": i} for i in range(REGISTROS_MAX + 50)]
    assert comparar(huella_de(S, registros=registros), huella_de(S, registros=registros[::-1])) == NADA
    rotados = registros[7:] + registros[:7]
    assert comparar(huella_de(S, registros=registros), huella_de(S, registros=rotados)) == NADA


def test_los_campos_que_cambiaron_salen_ordenados_y_con_tope():
    antes = _r([{"url": "https://x.test/1", **{f"c{i:02d}": i for i in range(40)}}])
    ahora = _r([{"url": "https://x.test/1", **{f"c{i:02d}": i + 1 for i in range(40)}}])
    campos = comparar(antes, ahora)["campos"]
    assert campos == sorted(campos) and len(campos) == 20
