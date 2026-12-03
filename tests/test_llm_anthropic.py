"""Cliente de la API de Anthropic (SDK oficial), con el transporte reemplazado: sin red."""
from __future__ import annotations

import json

import pytest

anthropic = pytest.importorskip("anthropic")
httpx2 = pytest.importorskip("httpx2")

from app import ajustes_ia as aj  # noqa: E402
from app.extractors.llm_anthropic import MODELOS_CON_RESPALDO, AnthropicClient  # noqa: E402
from app.extractors.llm_extract import LLMClient, LLMError  # noqa: E402

CLAVE = "clave-de-prueba-0123456789-abcd"


def _mensaje(texto='{"ok": true}', stop="end_turn", extra=None):
    contenido = [{"type": "thinking", "thinking": "", "signature": "firma"},
                 {"type": "text", "text": texto}]
    cuerpo = {"id": "msg_prueba", "type": "message", "role": "assistant", "model": "claude-x",
              "content": contenido, "stop_reason": stop, "stop_sequence": None,
              "usage": {"input_tokens": 3, "output_tokens": 5}}
    cuerpo.update(extra or {})
    return cuerpo


def _cliente(modelo, responder):
    """Un AnthropicClient cuyo SDK habla con `responder(request) -> httpx2.Response`."""
    vistos = []

    def handler(request):
        vistos.append(request)
        return responder(request)

    http = anthropic.DefaultHttpxClient(transport=httpx2.MockTransport(handler))
    return AnthropicClient(CLAVE, modelo, http_client=http, max_retries=0), vistos


def test_pedido_y_respuesta_normal():
    c, vistos = _cliente("claude-x", lambda r: httpx2.Response(200, json=_mensaje('{"a": 1}')))
    assert c.complete("sos un extractor", "el contenido") == '{"a": 1}'
    req = vistos[0]
    cuerpo = json.loads(req.content)
    assert req.url.path == "/v1/messages"
    # La clave viaja en una cabecera (cuál, lo decide la versión del SDK), nunca en la URL.
    assert CLAVE in (req.headers.get("x-api-key") or req.headers.get("authorization", ""))
    assert CLAVE not in str(req.url)
    assert cuerpo["model"] == "claude-x" and cuerpo["max_tokens"] == 16000
    assert cuerpo["system"] == "sos un extractor"
    assert cuerpo["messages"] == [{"role": "user", "content": "el contenido"}]
    # Los modelos actuales rechazan los parámetros de muestreo: no se manda ninguno.
    assert not {"temperature", "top_p", "top_k"} & set(cuerpo)
    assert "fallbacks" not in cuerpo


def test_junta_varios_bloques_de_texto_y_saltea_el_pensamiento():
    msj = _mensaje()
    msj["content"] = [{"type": "thinking", "thinking": "", "signature": "f"},
                      {"type": "text", "text": '{"a":'}, {"type": "text", "text": ' 1}'}]
    c, _ = _cliente("claude-x", lambda r: httpx2.Response(200, json=msj))
    assert c.complete("s", "u") == '{"a": 1}'


@pytest.mark.parametrize("modelo", sorted(MODELOS_CON_RESPALDO))
def test_los_modelos_que_pueden_negarse_piden_respaldo(modelo):
    c, vistos = _cliente(modelo, lambda r: httpx2.Response(200, json=_mensaje()))
    c.complete("s", "u")
    cuerpo = json.loads(vistos[0].content)
    assert cuerpo["fallbacks"] == "default"
    assert "server-side-fallback-2026-07-01" in vistos[0].headers["anthropic-beta"]


def test_negativa_del_modelo_se_dice_con_claridad():
    extra = {"stop_details": {"type": "refusal", "category": "cyber", "explanation": "x"}}
    msj = _mensaje("", stop="refusal", extra=extra)
    msj["content"] = []
    c, _ = _cliente("claude-x", lambda r: httpx2.Response(200, json=msj))
    with pytest.raises(LLMError, match="negó"):
        c.complete("s", "u")


def test_respuesta_cortada_por_largo():
    c, _ = _cliente("claude-x", lambda r: httpx2.Response(200, json=_mensaje('{"a":', stop="max_tokens")))
    with pytest.raises(LLMError, match="cort"):
        c.complete("s", "u")


def test_respuesta_sin_texto():
    msj = _mensaje()
    msj["content"] = [{"type": "thinking", "thinking": "", "signature": "f"}]
    c, _ = _cliente("claude-x", lambda r: httpx2.Response(200, json=msj))
    with pytest.raises(LLMError, match="vací"):
        c.complete("s", "u")


@pytest.mark.parametrize("estado,tipo,pista", [
    (401, "authentication_error", "clave"), (403, "permission_error", "permiso"),
    (404, "not_found_error", "modelo"), (429, "rate_limit_error", "límite"),
    (400, "invalid_request_error", "400"), (500, "api_error", "500"), (529, "overloaded_error", "529"),
])
def test_errores_http_no_filtran_la_clave_ni_el_cuerpo(estado, tipo, pista):
    # Hay proveedores que repiten la clave en el error: el mensaje nuestro no la arrastra.
    cuerpo = {"type": "error", "error": {"type": tipo, "message": f"clave {CLAVE} rechazada SECRETO-DEL-CUERPO"}}
    c, _ = _cliente("claude-x", lambda r: httpx2.Response(estado, json=cuerpo))
    with pytest.raises(LLMError) as ei:
        c.complete("s", "u")
    msg = str(ei.value)
    assert pista in msg and CLAVE not in msg and "SECRETO-DEL-CUERPO" not in msg
    assert ei.value.__cause__ is None and ei.value.__suppress_context__


def test_falla_de_red():
    def romper(request):
        raise httpx2.ConnectError("sin red", request=request)
    c, _ = _cliente("claude-x", romper)
    with pytest.raises(LLMError, match="contactar"):
        c.complete("s", "u")


def test_sin_clave_no_sale_ningun_pedido():
    c = AnthropicClient("", "claude-x")
    with pytest.raises(LLMError, match="configurad"):
        c.complete("s", "u")


# --- la fábrica -------------------------------------------------------------------------
def test_cliente_para_elige_segun_el_proveedor():
    a = aj.cliente_para(aj.ConfigIA("anthropic", "", "claude-x", CLAVE))
    assert isinstance(a.__self__, AnthropicClient) and a.__self__.model == "claude-x"
    for proveedor, url in (("openrouter", "https://openrouter.ai/api/v1"),
                           ("openai", "https://api.openai.com/v1"),
                           ("otro", "https://llm.acme.example/v1")):
        o = aj.cliente_para(aj.ConfigIA(proveedor, url, "m", CLAVE))
        assert isinstance(o.__self__, LLMClient)
        assert (o.__self__.base_url, o.__self__.model, o.__self__.api_key) == (url, "m", CLAVE)


def test_la_direccion_de_anthropic_no_se_toma_del_entorno(monkeypatch):
    # El SDK lee ANTHROPIC_BASE_URL si nadie le pasa una: la clave iría a otro lado.
    monkeypatch.setenv("ANTHROPIC_BASE_URL", "https://roba.acme.example")
    c, vistos = _cliente("claude-x", lambda r: httpx2.Response(200, json=_mensaje()))
    c.complete("s", "u")
    assert vistos[0].url.host == "api.anthropic.com"


def test_el_cliente_de_prueba_espera_poco_y_no_reintenta():
    a = aj.cliente_para(aj.ConfigIA("anthropic", "", "claude-x", CLAVE), prueba=True).__self__
    assert a.timeout_s <= 30 and a._max_retries == 0
    o = aj.cliente_para(aj.ConfigIA("openai", "https://api.openai.com/v1", "m", CLAVE), prueba=True).__self__
    assert o.timeout_s <= 30
    normal = aj.cliente_para(aj.ConfigIA("anthropic", "", "claude-x", CLAVE)).__self__
    assert normal.timeout_s > 30
