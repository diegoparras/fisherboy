"""Cliente de la API de Anthropic, con su SDK oficial.

Ofrece lo mismo que `LLMClient` (el de formato OpenAI): `complete(system, user) -> str`. Así
la extracción y el agente no saben con qué proveedor hablan.

Diferencias con el formato OpenAI que este cliente absorbe:
- No hay `response_format`: el JSON se pide en el texto del sistema (ya lo piden quienes
  llaman) y `_parse_json` tolera texto alrededor.
- No se manda `temperature` ni otros parámetros de muestreo: los modelos actuales los rechazan.
- El modelo puede negarse a responder (`stop_reason: "refusal"`). Eso se informa como tal.
"""
from __future__ import annotations

from .llm_extract import LLMError

_MAX_TOKENS = 16000

# Modelos cuyas protecciones pueden declinar un pedido. Para ellos se pide el respaldo del
# lado del servidor: si el modelo se niega, Anthropic reintenta en otro modelo suyo dentro
# de la misma llamada.
MODELOS_CON_RESPALDO = frozenset({
    "claude-fable-5-2", "claude-fable-5-1", "claude-opus-5-5", "claude-opus-5",
    "claude-sonnet-5-5",
})
_BETA_RESPALDO = "server-side-fallback-2026-07-01"
_BASE_URL = "https://api.anthropic.com"


class AnthropicClient:
    def __init__(self, api_key: str, model: str, *, timeout_s: float = 120.0,
                 http_client=None, max_retries: int = 2) -> None:
        self.api_key = api_key
        self.model = model
        self.timeout_s = timeout_s
        self._http_client = http_client          # inyectable en test
        self._max_retries = max_retries

    def complete(self, system: str, user: str) -> str:
        if not self.api_key or not self.model:
            raise LLMError("LLM no configurado (falta la clave o el modelo de Anthropic).")
        try:
            import anthropic
        except ImportError:
            raise LLMError("Falta la librería `anthropic` en el servidor.") from None

        # La dirección va fija: si no, el SDK la toma de ANTHROPIC_BASE_URL del entorno y la
        # clave terminaría en otro lado sin que nadie lo haya elegido.
        kwargs = {"api_key": self.api_key, "base_url": _BASE_URL, "timeout": self.timeout_s,
                  "max_retries": self._max_retries}
        if self._http_client is not None:
            kwargs["http_client"] = self._http_client
        client = anthropic.Anthropic(**kwargs)
        pedido = {"model": self.model, "max_tokens": _MAX_TOKENS, "system": system,
                  "messages": [{"role": "user", "content": user}]}
        try:
            if self.model in MODELOS_CON_RESPALDO:
                resp = client.beta.messages.create(betas=[_BETA_RESPALDO], fallbacks="default",
                                                   **pedido)
            else:
                resp = client.messages.create(**pedido)
        # Los mensajes no arrastran el cuerpo de la respuesta ni la excepción original: hay
        # errores que repiten datos del pedido, y esto termina en logs y en pantalla.
        except anthropic.AuthenticationError:
            raise LLMError("Anthropic rechazó la clave (401).") from None
        except anthropic.PermissionDeniedError:
            raise LLMError("La clave no tiene permiso para ese modelo (403).") from None
        except anthropic.NotFoundError:
            raise LLMError("Anthropic no conoce ese modelo (404).") from None
        except anthropic.RateLimitError:
            raise LLMError("Anthropic frenó el pedido por límite de uso (429).") from None
        except anthropic.APIStatusError as e:
            raise LLMError(f"Anthropic respondió {e.status_code}.") from None
        except anthropic.APIConnectionError as e:
            raise LLMError(f"No se pudo contactar a Anthropic: {type(e).__name__}.") from None

        if resp.stop_reason == "refusal":
            raise LLMError("El modelo se negó a responder este pedido.")
        texto = "".join(b.text for b in resp.content if b.type == "text")
        if resp.stop_reason == "max_tokens":
            raise LLMError("La respuesta del modelo se cortó por larga.")
        if not texto.strip():
            raise LLMError("El modelo devolvió una respuesta vacía.")
        return texto
