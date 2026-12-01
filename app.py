from concurrent.futures import ThreadPoolExecutor, as_completed
import pandas as pd
import requests
import streamlit as st

st.set_page_config(
    page_title="Bot Independiente MA (7/25/99) + MACD — OKX",
    page_icon="🤖",
    layout="wide",
)

st.title("🤖 Bot Escáner Independiente: Cruces MA (7, 25, 99) y MACD")
st.markdown(
    "Busca en **OKX** (**Futuros SWAP**, **Spot** o **Ambos**) en **15m, 1h, 4h y 1D** "
    "criptomonedas con señales en **MA 7 / MA 25 / MA 99** y/o **cruce MACD (12, 26, 9)**."
)

TIMEFRAME_MAP = {
    "15m": "15m",
    "1h": "1H",
    "4h": "4H",
    "1D": "1D",
}


@st.cache_data(ttl=900)
def obtener_pares_okx(
    mercados: tuple[str, ...], quote_ccy: str = "USDT"
) -> list[str]:
  pares = []
  for inst_type in mercados:
    url = f"https://www.okx.com/api/v5/public/instruments?instType={inst_type}"
    try:
      resp = requests.get(url, timeout=8)
      data = resp.json()
      if data.get("code") == "0":
        for item in data.get("data", []):
          if item.get("state") != "live":
            continue
          inst_id = item.get("instId", "")
          q_ccy = item.get("quoteCcy", "")
          # En SWAP de OKX, los perpetuos cotizados en USDT/USDC suelen tener quoteCcy == "USD"
          # y terminan en -USDT-SWAP o -USDC-SWAP; en SPOT quoteCcy coincide con USDT/USDC.
          es_valido = (
              q_ccy == quote_ccy
              or (inst_type in ("SWAP", "FUTURES") and f"-{quote_ccy}-" in inst_id)
          )
          if es_valido and inst_id:
            pares.append(inst_id)
    except Exception:
      pass
  return sorted(list(set(pares)))


def obtener_velas(
    inst_id: str, bar: str, limit: int = 160
) -> pd.DataFrame | None:
  url = (
      f"https://www.okx.com/api/v5/market/candles?instId={inst_id}"
      f"&bar={bar}&limit={limit}"
  )
  try:
    resp = requests.get(url, timeout=6)
    data = resp.json()
    if data.get("code") == "0" and data.get("data"):
      df = pd.DataFrame(
          data["data"],
          columns=[
              "ts",
              "o",
              "high",
              "low",
              "c",
              "vol",
              "volCcy",
              "volCcyQuote",
              "confirm",
          ],
      )
      df = df.iloc[::-1].reset_index(drop=True)
      df["c"] = pd.to_numeric(df["c"], errors="coerce")
      df["volCcyQuote"] = pd.to_numeric(df["volCcyQuote"], errors="coerce")
      df = df.dropna(subset=["c"])
      if len(df) >= 105:
        return df
  except Exception:
    pass
  return None


def calcular_macd(
    close: pd.Series, fast: int = 12, slow: int = 26, signal: int = 9
) -> tuple[pd.Series, pd.Series, pd.Series]:
  ema_fast = close.ewm(span=fast, adjust=False).mean()
  ema_slow = close.ewm(span=slow, adjust=False).mean()
  macd_line = ema_fast - ema_slow
  signal_line = macd_line.ewm(span=signal, adjust=False).mean()
  hist_line = macd_line - signal_line
  return macd_line, signal_line, hist_line


def clasificar_mercado(inst_id: str) -> str:
  if "-SWAP" in inst_id:
    return "Futuros (SWAP)"
  if "-FUTURES" in inst_id or inst_id.count("-") >= 2:
    return "Futuros"
  return "Spot"


def analizar_par_temporalidad(
    inst_id: str,
    tf_label: str,
    umbral_ma_pct: float,
    pares_ma: tuple[str, ...],
    buscar_ma: bool,
    buscar_macd: bool,
    incluir_pre_macd: bool,
    umbral_macd_pct: float,
) -> list[dict]:
  bar = TIMEFRAME_MAP[tf_label]
  df = obtener_velas(inst_id, bar, limit=160)
  if df is None:
    return []

  close = df["c"]
  precio = float(close.iloc[-1])
  if precio <= 0:
    return []

  vol_24h_aprox = (
      float(df["volCcyQuote"].tail(24).sum())
      if "volCcyQuote" in df
      else 0.0
  )
  mercado = clasificar_mercado(inst_id)
  hallazgos = []

  if buscar_ma and pares_ma:
    ma7 = close.rolling(window=7).mean()
    ma25 = close.rolling(window=25).mean()
    ma99 = close.rolling(window=99).mean()

    m7_c, m25_c, m99_c = (
        float(ma7.iloc[-1]),
        float(ma25.iloc[-1]),
        float(ma99.iloc[-1]),
    )
    m7_p, m25_p, m99_p = (
        float(ma7.iloc[-2]),
        float(ma25.iloc[-2]),
        float(ma99.iloc[-2]),
    )

    if not any(pd.isna(x) for x in [m7_c, m25_c, m99_c, m7_p, m25_p, m99_p]):
      combos = [
          ("MA 7 / MA 25", m7_c, m25_c, m7_p, m25_p),
          ("MA 25 / MA 99", m25_c, m99_c, m25_p, m99_p),
          ("MA 7 / MA 99", m7_c, m99_c, m7_p, m99_p),
      ]
      for nombre_cruce, fc, sc, fp, sp in combos:
        if nombre_cruce not in pares_ma:
          continue
        diff_pct = abs(fc - sc) / sc * 100
        diff_prev_pct = abs(fp - sp) / sp * 100
        ya_cruzo = (fp - sp) * (fc - sc) <= 0
        cerca = diff_pct <= umbral_ma_pct

        if ya_cruzo or cerca:
          if ya_cruzo:
            estado = "🔥 Cruce MA"
            direccion = (
                "ALCISTA (cruce al alza)"
                if fc > sc
                else "BAJISTA (cruce a la baja)"
            )
          else:
            convergiendo = diff_pct < diff_prev_pct
            estado = (
                "⏳ A punto de cruzar MA"
                if convergiendo
                else "👀 Próximo a umbral MA"
            )
            direccion = (
                "Probable ALCISTA (MA corta sube)"
                if fc < sc
                else "Probable BAJISTA (MA corta baja)"
            )

          hallazgos.append({
              "Mercado": mercado,
              "Par": inst_id,
              "TF": tf_label,
              "Indicador": nombre_cruce,
              "Señal": estado,
              "Dirección": direccion,
              "Distancia (%)": round(diff_pct, 3),
              "Precio": precio,
              "Detalle": (
                  f"MA7={m7_c:.6g} | MA25={m25_c:.6g} | MA99={m99_c:.6g}"
              ),
              "Vol. 24 velas": round(vol_24h_aprox, 0),
          })

  if buscar_macd:
    macd_s, sig_s, hist_s = calcular_macd(close)
    mc, mp = float(macd_s.iloc[-1]), float(macd_s.iloc[-2])
    sc_val, sp_val = float(sig_s.iloc[-1]), float(sig_s.iloc[-2])
    hc, hp = float(hist_s.iloc[-1]), float(hist_s.iloc[-2])

    if not any(pd.isna(x) for x in [mc, mp, sc_val, sp_val, hc, hp]):
      cruzo_alcista = (mp <= sp_val) and (mc > sc_val)
      cruzo_bajista = (mp >= sp_val) and (mc < sc_val)
      dist_macd_pct = abs(mc - sc_val) / precio * 100
      dist_prev_pct = abs(mp - sp_val) / precio * 100

      if cruzo_alcista:
        hallazgos.append({
            "Mercado": mercado,
            "Par": inst_id,
            "TF": tf_label,
            "Indicador": "MACD (12,26,9)",
            "Señal": "⚡ Cruce MACD Alcista",
            "Dirección": "ALCISTA (MACD cruza sobre Señal)",
            "Distancia (%)": round(dist_macd_pct, 4),
            "Precio": precio,
            "Detalle": f"MACD={mc:.6g} | Signal={sc_val:.6g} | Hist={hc:+.6g}",
            "Vol. 24 velas": round(vol_24h_aprox, 0),
        })
      elif cruzo_bajista:
        hallazgos.append({
            "Mercado": mercado,
            "Par": inst_id,
            "TF": tf_label,
            "Indicador": "MACD (12,26,9)",
            "Señal": "🔻 Cruce MACD Bajista",
            "Dirección": "BAJISTA (MACD cruza bajo Señal)",
            "Distancia (%)": round(dist_macd_pct, 4),
            "Precio": precio,
            "Detalle": f"MACD={mc:.6g} | Signal={sc_val:.6g} | Hist={hc:+.6g}",
            "Vol. 24 velas": round(vol_24h_aprox, 0),
        })
      elif incluir_pre_macd and dist_macd_pct <= umbral_macd_pct:
        convergiendo = dist_macd_pct < dist_prev_pct
        estado_macd = (
            "⏳ A punto de cruzar MACD"
            if convergiendo
            else "👀 Cerca de cruce MACD"
        )
        dir_macd = (
            "Probable ALCISTA (MACD sube hacia Señal)"
            if mc < sc_val
            else "Probable BAJISTA (MACD baja hacia Señal)"
        )
        hallazgos.append({
            "Mercado": mercado,
            "Par": inst_id,
            "TF": tf_label,
            "Indicador": "MACD (12,26,9)",
            "Señal": estado_macd,
            "Dirección": dir_macd,
            "Distancia (%)": round(dist_macd_pct, 4),
            "Precio": precio,
            "Detalle": f"MACD={mc:.6g} | Signal={sc_val:.6g} | Hist={hc:+.6g}",
            "Vol. 24 velas": round(vol_24h_aprox, 0),
        })

  return hallazgos


# --- Barra lateral ---
st.sidebar.header("Configuración del Bot")

modo_mercado = st.sidebar.selectbox(
    "Mercado OKX",
    ["Futuros (SWAP)", "Futuros (SWAP + FUTURES)", "Spot", "Ambos (Futuros + Spot)"],
    index=0,
)
quote_ccy = st.sidebar.selectbox("Moneda cotizada", ["USDT", "USDC"], index=0)

if modo_mercado == "Futuros (SWAP)":
  mercados_api = ("SWAP",)
elif modo_mercado == "Futuros (SWAP + FUTURES)":
  mercados_api = ("SWAP", "FUTURES")
elif modo_mercado == "Spot":
  mercados_api = ("SPOT",)
else:
  mercados_api = ("SWAP", "FUTURES", "SPOT")

timeframes_sel = st.sidebar.multiselect(
    "Temporalidades",
    ["15m", "1h", "4h", "1D"],
    default=["15m", "1h", "4h", "1D"],
)

st.sidebar.subheader("Indicadores a buscar")
buscar_ma = st.sidebar.checkbox("Buscar MA 7, MA 25 y MA 99", value=True)
pares_ma_sel = st.sidebar.multiselect(
    "Pares de medias móviles",
    ["MA 7 / MA 25", "MA 25 / MA 99", "MA 7 / MA 99"],
    default=["MA 7 / MA 25", "MA 25 / MA 99"],
    disabled=not buscar_ma,
)
umbral_ma_pct = st.sidebar.slider(
    "Umbral cercanía MA (%)",
    min_value=0.10,
    max_value=3.00,
    value=0.75,
    step=0.05,
    disabled=not buscar_ma,
)

buscar_macd = st.sidebar.checkbox("Buscar cruce MACD (12, 26, 9)", value=True)
incluir_pre_macd = st.sidebar.checkbox(
    "Incluir MACD a punto de cruzar",
    value=True,
    disabled=not buscar_macd,
)
umbral_macd_pct = st.sidebar.slider(
    "Umbral cercanía MACD (% del precio)",
    min_value=0.01,
    max_value=0.50,
    value=0.08,
    step=0.01,
    disabled=not (buscar_macd and incluir_pre_macd),
)

st.sidebar.subheader("Rendimiento")
max_pares = st.sidebar.slider(
    "Máx. pares a escanear (0 = todos)",
    min_value=0,
    max_value=500,
    value=150,
    step=25,
)
hilos = st.sidebar.slider("Hilos paralelos", min_value=4, max_value=20, value=10, step=2)

todos_pares = obtener_pares_okx(mercados_api, quote_ccy)
pares_objetivo = todos_pares if max_pares == 0 else todos_pares[:max_pares]

st.sidebar.caption(
    f"Disponibles en OKX: `{len(todos_pares)}` | A escanear: `{len(pares_objetivo)}`"
)

# --- Ejecución ---
if st.button("🚀 Ejecutar Bot de Cruces (MA + MACD)"):
  if not timeframes_sel:
    st.warning("Selecciona al menos una temporalidad.")
  elif not buscar_ma and not buscar_macd:
    st.warning("Activa al menos MA (7/25/99) o MACD.")
  elif not pares_objetivo:
    st.error("No se pudieron obtener pares desde OKX.")
  else:
    tareas = [(par, tf) for par in pares_objetivo for tf in timeframes_sel]
    total_tareas = len(tareas)
    resultados = []

    barra = st.progress(0)
    estado = st.empty()
    hechas = 0

    with ThreadPoolExecutor(max_workers=hilos) as pool:
      futuros = {
          pool.submit(
              analizar_par_temporalidad,
              par,
              tf,
              umbral_ma_pct,
              tuple(pares_ma_sel),
              buscar_ma,
              buscar_macd,
              incluir_pre_macd,
              umbral_macd_pct,
          ): (par, tf)
          for par, tf in tareas
      }
      for fut in as_completed(futuros):
        hechas += 1
        par, tf = futuros[fut]
        try:
          res_lista = fut.result()
          if res_lista:
            resultados.extend(res_lista)
        except Exception:
          pass

        if hechas % 10 == 0 or hechas == total_tareas:
          barra.progress(hechas / total_tareas)
          estado.caption(
              f"Escaneando {hechas}/{total_tareas} ({par} · {tf})..."
          )

    estado.empty()
    barra.empty()

    if not resultados:
      st.info(
          "No se detectaron cruces ni cercanías con los umbrales actuales. "
          "Intenta ampliar los umbrales (%) en la barra lateral."
      )
    else:
      df_res = pd.DataFrame(resultados).sort_values(
          by=["Distancia (%)", "TF"], ascending=[True, True]
      )
      st.success(f"Señales detectadas: **{len(df_res)}**")

      col_f1, col_f2, col_f3 = st.columns(3)
      with col_f1:
        mercados_disp = sorted(df_res["Mercado"].unique().tolist())
        merc_filtro = st.multiselect(
            "Filtrar por mercado",
            options=mercados_disp,
            default=mercados_disp,
        )
      with col_f2:
        tf_filtro = st.multiselect(
            "Filtrar por temporalidad",
            options=timeframes_sel,
            default=timeframes_sel,
        )
      with col_f3:
        tipos_disp = sorted(df_res["Indicador"].unique().tolist())
        ind_filtro = st.multiselect(
            "Filtrar por indicador",
            options=tipos_disp,
            default=tipos_disp,
        )

      df_filtrado = df_res[
          df_res["Mercado"].isin(merc_filtro)
          & df_res["TF"].isin(tf_filtro)
          & df_res["Indicador"].isin(ind_filtro)
      ]
      st.dataframe(df_filtrado, use_container_width=True, hide_index=True)
