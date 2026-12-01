# --- CARGA DE MERCADOS (SPOT Y FUTUROS/PERPETUOS) DESDE OKX ---
@st.cache_data(ttl=3600)
def obtener_mercados_okx(demo: bool) -> list[dict]:
    exchange = ccxt.okx({
        "enableRateLimit": True,
        "options": {
            "defaultType": "swap",
        },
    })
    if demo:
        exchange.set_sandbox_mode(True)

    markets = exchange.load_markets(True)

    lista = []
    vistos = set()

    for symbol, m in markets.items():
        if not m.get("active", True):
            continue

        m_type = (m.get("type") or "").lower()
        es_futuro = m_type in ("swap", "future") or bool(m.get("swap")) or bool(m.get("future"))
        es_spot = m_type == "spot" or bool(m.get("spot"))

        if es_futuro:
            etiqueta_tipo = "FUTURO"
        elif es_spot:
            etiqueta_tipo = "SPOT"
        else:
            continue

        clave_unica = f"{etiqueta_tipo}:{symbol}"
        if clave_unica in vistos:
            continue
        vistos.add(clave_unica)

        lista.append({
            "symbol": symbol,
            "base": m.get("base", ""),
            "quote": m.get("quote", ""),
            "tipo": etiqueta_tipo,
            "display": f"[{etiqueta_tipo}] {symbol}",
        })

    # Ordenar: primero pares USDT, luego FUTURO antes que SPOT y alfabético
    lista.sort(key=lambda x: (
        0 if x["quote"] == "USDT" else 1,
        0 if x["tipo"] == "FUTURO" else 1,
        x["symbol"],
    ))
    return lista


# --- DESCARGA DE VELAS DESDE OKX ---
def cargar_velas_okx(symbol: str, timeframe: str, limit: int, demo: bool) -> pd.DataFrame:
    es_derivado = (":USDT" in symbol) or ("-SWAP" in symbol) or ("/USDT:" in symbol)
    exchange = ccxt.okx({
        "enableRateLimit": True,
        "options": {
            "defaultType": "swap" if es_derivado else "spot",
        },
    })
    if demo:
        exchange.set_sandbox_mode(True)

    exchange.load_markets()
    ohlcv = exchange.fetch_ohlcv(symbol, timeframe=timeframe, limit=limit)
    df = pd.DataFrame(ohlcv, columns=["timestamp", "Open", "High", "Low", "Close", "Volume"])
    df["timestamp"] = pd.to_datetime(df["timestamp"], unit="ms")
    df.set_index("timestamp", inplace=True)
    return df
