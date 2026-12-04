"""Las rutas REST de Fisherboy, repartidas por área.

Cada módulo tiene una o más funciones `registrar...(app, ...)` que definen sus rutas con
`@app.get(...)`, igual que `app/ajustes_api.py`. Las llama `create_app` (en `app/main.py`), que
es quien arma el estado y decide el orden de registro. Lo compartido viaja en un `Contexto`
(ver `contexto.py`), no en globales de módulo.
"""
