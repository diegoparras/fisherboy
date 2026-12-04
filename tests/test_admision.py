"""La puerta de admisión: lo que valida y arma un trabajo antes de encolarlo.

Es la misma para un trabajo suelto (`POST /api/jobs`) y para cada dirección de un lote.
"""
from __future__ import annotations

import pytest

from app.api.admision import Rechazo, armar_sobre
from app.models import JobRequest, JobStatus
from app.privacy_policy import get_policy
from app.security import auth
from tests.conftest import make_settings

URL = "https://ejemplo.com/pagina"


def _armar(pedido: dict, *, role="dios", dueno="dios", owner_jti="jti-1", origen="pantalla",
           **ajustes):
    settings = make_settings(**ajustes)
    policy = get_policy(settings.privacy_matrix_path)
    req = JobRequest(**{"url": URL, **pedido})
    return armar_sobre(settings, policy, req, role=role, dueno=dueno, owner_jti=owner_jti,
                       origen=origen)


def test_un_pedido_comun_sale_pendiente_y_con_su_dueno():
    s = _armar({})
    assert str(s.source_url) == URL and s.status == JobStatus.PENDIENTE
    assert s.rol.value == "dios" and len(s.job_id) == 32
    assert s.meta["dueno"] == "dios" and s.meta["owner_jti"] == "jti-1"
    assert s.meta["origen"] == "pantalla" and s.meta["max_tier"] == 3


def test_cada_trabajo_tiene_su_id():
    assert _armar({}).job_id != _armar({}).job_id


def test_sin_dueno_ni_login_el_sobre_no_los_inventa():
    s = _armar({}, role="humano", dueno=None, owner_jti=None)
    assert "dueno" not in s.meta and "owner_jti" not in s.meta


def test_las_opciones_viajan_en_el_sobre():
    s = _armar({"tier_hint": 2, "capture_api": True, "proxy": "http://8.8.8.8:8080",
                "cookies": "sid=1", "session": "mi-sitio", "output_format": "json",
                "actions": [{"do": "click", "sel": "#x"}]})
    assert s.meta["tier_hint"] == 2 and s.meta["capture_api"] is True
    assert s.meta["proxy"] == "http://8.8.8.8:8080" and s.meta["cookies"] == "sid=1"
    assert s.meta["session"] == "mi-sitio" and s.output_format.value == "json"
    assert s.meta["actions"] == [{"do": "click", "sel": "#x"}]


def test_el_tope_de_paginas_del_servidor_manda():
    s = _armar({"crawl_depth": 1, "max_pages": 200}, CRAWL_MAX_PAGES=30)
    assert s.meta["max_pages"] == 30


@pytest.mark.parametrize("pedido,role,status,dice", [
    ({"privacy_mode": "directo"}, "humano", 403, ""),                 # rol × modo
    ({"tier_hint": 3}, "humano", 403, "tier"),                        # capacidad
    ({"proxy": "http://8.8.8.8:8080"}, "humano", 403, "proxy"),
    ({"proxy": "http://127.0.0.1:8080"}, "dios", 400, "proxy inválido"),
    ({"callback_url": "http://127.0.0.1/aviso"}, "dios", 400, "callback_url inválido"),
    ({"actions": [{"do": "no-existe"}]}, "dios", 400, ""),
])
def test_lo_que_no_se_admite_se_rechaza_con_su_codigo(pedido, role, status, dice):
    with pytest.raises(Rechazo) as e:
        _armar(pedido, role=role, dueno=role)
    assert e.value.status == status and dice in e.value.detalle


def test_una_sesion_guardada_pide_tener_dueno():
    with pytest.raises(Rechazo) as e:
        _armar({"session": "mi-sitio"}, role="humano", dueno=None, owner_jti=None)
    assert e.value.status == 403 and "iniciar sesión" in e.value.detalle


def test_armar_no_toca_redis():
    """La cola no aparece por ningún lado: armar es validar y nada más (el lote arma cientos
    antes de decidir si admite)."""
    import inspect

    from app.api import admision
    fuente = inspect.getsource(admision)
    assert "queue" not in fuente and "redis" not in fuente.lower()


# --------------------------------------------------------------------------- el tope de un lote
@pytest.mark.parametrize("rol,tope", [("humano", 20), ("angel", 100), ("dios", 500)])
def test_cada_rol_tiene_su_tope_de_direcciones_por_lote(rol, tope):
    assert auth.caps_for(rol)["lotes"] == tope


def test_las_opciones_de_los_lotes_tienen_sus_valores_por_defecto():
    s = make_settings()
    assert (s.lote_tanda, s.max_lotes_per_hour, s.lote_corte_s) == (3, 20, 1800)
    s = make_settings(LOTE_TANDA=8, MAX_LOTES_PER_HOUR=0, LOTE_CORTE_S=0)
    assert (s.lote_tanda, s.max_lotes_per_hour, s.lote_corte_s) == (8, 0, 0)
    assert make_settings(LOTE_CORTE_S=-5).lote_corte_s == 0
