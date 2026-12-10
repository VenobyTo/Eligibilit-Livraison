"""API FastAPI pour l'éligibilité à la livraison express.

Fonctionnalités :
- Chargement de l'artefact ML pré-entraîné au démarrage (sans ré-entraînement au boot)
- Inférence unitaire (/predict) et par lot (/predict/batch)
- Observabilité 4 piliers :
  * Métriques JSON (/metrics) & Prometheus (/metrics/prometheus) [ADR-0008]
  * Traces distribuées W3C (X-Trace-ID, X-Span-ID, /monitoring/traces) [ADR-0009]
  * Logs structurés JSON sur stdout [ADR-0010]
  * Monitoring de performance ML & détection de dérive (drift_alert) [ADR-0011]
- Flux temps-réel (Server-Sent Events) et interface logisticien (/logisticien, /stream/orders, /stream/order)
- Ré-entraînement à la demande (/train)
"""

from __future__ import annotations

import asyncio
import json
import logging
import sys
import time
import uuid
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from typing import Any

import joblib
import pandas as pd
from fastapi import FastAPI, HTTPException, Request, status
from fastapi.responses import HTMLResponse, PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field

from eligibilite_livraison.config import (
    ARTIFACTS_DIR,
    DEFAULT_THRESHOLD,
    MODEL_VERSION,
    PROJECT_NAME,
)
from eligibilite_livraison.predict import (
    batch_predict_orders,
    predict_order_eligibility,
)


class JsonLogFormatter(logging.Formatter):
    """Formateur de logs structurés JSON sur stdout (compatible Promtail / Grafana Loki)."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "service": PROJECT_NAME,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for field in ("trace_id", "span_id", "method", "path", "status_code", "duration_ms"):
            if hasattr(record, field):
                payload[field] = getattr(record, field)
        return json.dumps(payload, ensure_ascii=False)


def _configure_json_logger() -> logging.Logger:
    log = logging.getLogger("eligibilite_livraison.api")
    if not log.handlers:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonLogFormatter())
        log.addHandler(handler)
    log.setLevel(logging.INFO)
    log.propagate = False
    return log


logger = _configure_json_logger()

# État en mémoire du modèle et des 4 piliers d'observabilité
_model: Any = None
_start_time: float = time.time()
_monitoring_state: dict[str, Any] = {
    "total_requests": 0,
    "total_predictions": 0,
    "eligible_predictions": 0,
    "not_eligible_predictions": 0,
    "low_confidence_predictions": 0,
    "probability_sum": 0.0,
    "latency_ms_sum": 0.0,
    "error_count": 0,
}

# Tampon des traces distribuées récentes (ADR-0009)
_recent_traces: list[dict[str, Any]] = []

# Files d'abonnés pour le streaming temps-réel (SSE) vers l'interface logisticien
_stream_subscribers: list[asyncio.Queue[dict[str, Any]]] = []
_recent_stream_events: list[dict[str, Any]] = []


def load_model() -> Any:
    """Charge le modèle sérialisé depuis le dossier d'artefacts sans ré-entraîner."""
    global _model
    model_path = ARTIFACTS_DIR / "express_delivery_model.joblib"
    if model_path.exists():
        try:
            _model = joblib.load(model_path)
            logger.info("Modèle chargé depuis %s", model_path)
        except Exception as exc:
            logger.error("Impossible de charger le modèle (%s) : %s", model_path, exc)
            _model = None
    else:
        logger.warning(
            "Aucun artefact modèle trouvé à %s. Lancez l'orchestrateur ou POST /train.",
            model_path,
        )
        _model = None
    return _model


def _load_training_metrics() -> dict[str, float]:
    """Lit les dernières métriques d'évaluation ML depuis artifacts/metrics.json."""
    metrics_path = ARTIFACTS_DIR / "metrics.json"
    if metrics_path.exists():
        try:
            return json.loads(metrics_path.read_text(encoding="utf-8"))
        except Exception:
            return {}
    return {}


def _record_prediction(result: dict[str, Any], latency_ms: float) -> None:
    """Met à jour les compteurs de monitoring temps-réel (API + dérive ML)."""
    _monitoring_state["total_predictions"] += 1
    proba = float(result.get("probability", 0.0))
    if result.get("express_eligible"):
        _monitoring_state["eligible_predictions"] += 1
    else:
        _monitoring_state["not_eligible_predictions"] += 1
    if 0.40 <= proba <= 0.60:
        _monitoring_state["low_confidence_predictions"] += 1
    _monitoring_state["probability_sum"] += proba
    _monitoring_state["latency_ms_sum"] += latency_ms


def _compute_ml_live_metrics() -> dict[str, Any]:
    """Calcule les indicateurs ML en direct et l'alerte de dérive (Prediction Drift)."""
    total = _monitoring_state["total_predictions"]
    avg_proba = round(_monitoring_state["probability_sum"] / total, 4) if total > 0 else 0.0
    express_rate = round(_monitoring_state["eligible_predictions"] / total, 4) if total > 0 else 0.0
    low_conf_rate = (
        round(_monitoring_state["low_confidence_predictions"] / total, 4) if total > 0 else 0.0
    )
    drift_alert = bool(
        total >= 20 and (express_rate < 0.15 or express_rate > 0.95 or low_conf_rate > 0.35)
    )
    return {
        "eligible_predictions": _monitoring_state["eligible_predictions"],
        "not_eligible_predictions": _monitoring_state["not_eligible_predictions"],
        "express_rate": express_rate,
        "avg_predicted_probability": avg_proba,
        "low_confidence_rate": low_conf_rate,
        "drift_alert": drift_alert,
    }


async def _publish_stream_event(event: dict[str, Any]) -> None:
    """Diffuse une notification de commande temps-réel à tous les logisticiens connectés."""
    _recent_stream_events.append(event)
    if len(_recent_stream_events) > 50:
        _recent_stream_events.pop(0)
    for queue in list(_stream_subscribers):
        try:
            queue.put_nowait(event)
        except asyncio.QueueFull:
            pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Cycle de vie FastAPI : charge uniquement l'artefact ML existant (aucun ré-entraînement au démarrage)."""
    global _start_time
    _start_time = time.time()
    load_model()
    yield


app = FastAPI(
    title=f"API {PROJECT_NAME}",
    description="Microservice MLOps d'inférence, observabilité (métriques/traces/logs/drift ML) et streaming temps-réel",
    version=MODEL_VERSION,
    lifespan=lifespan,
)


@app.middleware("http")
async def observability_middleware(request: Request, call_next):
    """Middleware d'observabilité : propagation de trace W3C, chronométrage et logs structurés JSON."""
    trace_id = request.headers.get("X-Trace-ID") or uuid.uuid4().hex
    span_id = uuid.uuid4().hex[:16]
    start = time.perf_counter()

    _monitoring_state["total_requests"] += 1
    response = await call_next(request)
    duration_ms = round((time.perf_counter() - start) * 1000.0, 3)

    if response.status_code >= 400:
        _monitoring_state["error_count"] += 1

    response.headers["X-Trace-ID"] = trace_id
    response.headers["X-Span-ID"] = span_id
    response.headers["X-Process-Time-Ms"] = str(duration_ms)

    span_record = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "trace_id": trace_id,
        "span_id": span_id,
        "method": request.method,
        "path": request.url.path,
        "status_code": response.status_code,
        "duration_ms": duration_ms,
    }
    _recent_traces.append(span_record)
    if len(_recent_traces) > 100:
        _recent_traces.pop(0)

    logger.info(
        "HTTP %s %s -> %s (%.3f ms)",
        request.method,
        request.url.path,
        response.status_code,
        duration_ms,
        extra={
            "trace_id": trace_id,
            "span_id": span_id,
            "method": request.method,
            "path": request.url.path,
            "status_code": response.status_code,
            "duration_ms": duration_ms,
        },
    )
    return response


class OrderInput(BaseModel):
    """Schéma validé d'une commande unitaire (sans données personnelles nominatives - RGPD)."""

    order_id: str | None = Field(default=None, description="Identifiant pseudonymisé de la commande")
    hour: int = Field(..., ge=0, le=23, description="Heure de passage de la commande (0-23)")
    day_of_week: int = Field(..., ge=0, le=6, description="Jour de la semaine (0=lundi, 6=dimanche)")
    weekend: int = Field(..., ge=0, le=1, description="Indicateur week-end (1) ou semaine (0)")
    distance_km: float = Field(..., ge=0, description="Distance de livraison en km")
    order_value_eur: float = Field(..., ge=0, description="Montant du panier en euros")
    weight_kg: float = Field(..., ge=0, description="Poids du colis en kg")
    stock_available: int = Field(..., ge=0, le=1, description="Disponibilité en stock (1 ou 0)")
    preparation_time_min: float = Field(..., ge=0, description="Temps estimé de préparation en minutes")
    carrier_capacity: float = Field(..., ge=0, description="Capacité du transporteur")
    weather: str = Field(..., description="Conditions météo (ex: clear, normal, rain, snow...)")
    delivery_zone: str = Field(..., description="Zone de livraison (centre, suburb, rural...)")
    customer_type: str = Field(..., description="Type de client (individual, business, standard, premium)")


class PredictionResponse(BaseModel):
    """Résultat de prédiction pour une commande."""

    order_id: str | None = None
    express_eligible: bool
    decision: str
    probability: float
    model_version: str
    prediction_timestamp: str


class BatchPredictionRequest(BaseModel):
    """Requête de prédiction par lot."""

    orders: list[OrderInput]
    threshold: float = Field(default=DEFAULT_THRESHOLD, ge=0.0, le=1.0)


class HealthResponse(BaseModel):
    """État de santé global du microservice (API + ML + Base de données)."""

    status: str
    project: str
    model_version: str
    model_loaded: bool
    database_connected: bool
    database_type: str
    uptime_seconds: float


class MetricsResponse(BaseModel):
    """Indicateurs de monitoring de l'API et de la performance du modèle ML."""

    uptime_seconds: float
    model_version: str
    model_loaded: bool
    api_metrics: dict[str, Any]
    ml_training_metrics: dict[str, float]
    ml_live_monitoring: dict[str, Any]


@app.get("/", tags=["Monitoring"])
def root():
    """Point d'entrée racine."""
    return {
        "message": f"Bienvenue sur l'API {PROJECT_NAME}",
        "docs": "/docs",
        "health": "/health",
        "metrics_json": "/metrics",
        "metrics_prometheus": "/metrics/prometheus",
        "traces": "/monitoring/traces",
        "logisticien_realtime_ui": "/logisticien",
    }


@app.get("/health", response_model=HealthResponse, tags=["Monitoring"])
def health():
    """Vérifie l'état de santé du service, du modèle chargé et de la base de données."""
    db_connected = False
    try:
        from eligibilite_livraison.infrastructure.implementation.mongo_order_repository import (
            MongoOrderRepository,
        )

        repo = MongoOrderRepository()
        db_connected = repo.is_connected()
        repo.close()
    except Exception:
        db_connected = False

    return HealthResponse(
        status="healthy" if _model is not None else "degraded",
        project=PROJECT_NAME,
        model_version=MODEL_VERSION,
        model_loaded=_model is not None,
        database_connected=db_connected,
        database_type="MongoDB",
        uptime_seconds=round(time.time() - _start_time, 2),
    )


@app.get("/metrics", response_model=MetricsResponse, tags=["Monitoring"])
def metrics():
    """Expose les métriques de performance système (API) et Machine Learning (entraînement + dérive temps-réel)."""
    total = _monitoring_state["total_predictions"]
    avg_latency = round(_monitoring_state["latency_ms_sum"] / total, 3) if total > 0 else 0.0

    return MetricsResponse(
        uptime_seconds=round(time.time() - _start_time, 2),
        model_version=MODEL_VERSION,
        model_loaded=_model is not None,
        api_metrics={
            "total_requests": _monitoring_state["total_requests"],
            "total_predictions": total,
            "error_count": _monitoring_state["error_count"],
            "avg_latency_ms": avg_latency,
            "active_stream_subscribers": len(_stream_subscribers),
        },
        ml_training_metrics=_load_training_metrics(),
        ml_live_monitoring=_compute_ml_live_metrics(),
    )


@app.get("/metrics/prometheus", response_class=PlainTextResponse, tags=["Monitoring"])
def prometheus_metrics():
    """Expose les métriques API et ML au format standard Prometheus (scraping Prometheus/Grafana)."""
    total = _monitoring_state["total_predictions"]
    avg_latency = round(_monitoring_state["latency_ms_sum"] / total, 3) if total > 0 else 0.0
    ml_live = _compute_ml_live_metrics()
    ml_train = _load_training_metrics()
    uptime = round(time.time() - _start_time, 2)

    lines = [
        "# HELP eligibilite_http_requests_total Nombre total de requetes HTTP recues",
        "# TYPE eligibilite_http_requests_total counter",
        f"eligibilite_http_requests_total {_monitoring_state['total_requests']}",
        "# HELP eligibilite_http_errors_total Nombre total de reponses HTTP en erreur (4xx/5xx)",
        "# TYPE eligibilite_http_errors_total counter",
        f"eligibilite_http_errors_total {_monitoring_state['error_count']}",
        "# HELP eligibilite_predictions_total Nombre total de predictions ML effectuees",
        "# TYPE eligibilite_predictions_total counter",
        f"eligibilite_predictions_total {total}",
        "# HELP eligibilite_avg_latency_ms Latence moyenne d'inference en millisecondes",
        "# TYPE eligibilite_avg_latency_ms gauge",
        f"eligibilite_avg_latency_ms {avg_latency}",
        "# HELP eligibilite_model_loaded Indique si le modele ML est charge en memoire (1=oui, 0=non)",
        "# TYPE eligibilite_model_loaded gauge",
        f"eligibilite_model_loaded {1 if _model is not None else 0}",
        "# HELP eligibilite_uptime_seconds Duree de fonctionnement du service en secondes",
        "# TYPE eligibilite_uptime_seconds gauge",
        f"eligibilite_uptime_seconds {uptime}",
        "# HELP eligibilite_ml_express_rate Taux de commandes predites eligibles express en production",
        "# TYPE eligibilite_ml_express_rate gauge",
        f"eligibilite_ml_express_rate {ml_live['express_rate']}",
        "# HELP eligibilite_ml_avg_probability Probabilite moyenne predite en production",
        "# TYPE eligibilite_ml_avg_probability gauge",
        f"eligibilite_ml_avg_probability {ml_live['avg_predicted_probability']}",
        "# HELP eligibilite_ml_low_confidence_rate Taux de predictions incertaines (0.40 <= p <= 0.60)",
        "# TYPE eligibilite_ml_low_confidence_rate gauge",
        f"eligibilite_ml_low_confidence_rate {ml_live['low_confidence_rate']}",
        "# HELP eligibilite_ml_drift_alert Alerte de derive des predictions ML (1=alerte, 0=ok)",
        "# TYPE eligibilite_ml_drift_alert gauge",
        f"eligibilite_ml_drift_alert {1 if ml_live['drift_alert'] else 0}",
    ]
    if "accuracy" in ml_train:
        lines.extend([
            "# HELP eligibilite_ml_training_accuracy Accuracy du modele actif lors du dernier entrainement",
            "# TYPE eligibilite_ml_training_accuracy gauge",
            f"eligibilite_ml_training_accuracy {ml_train['accuracy']}",
        ])
    if "roc_auc" in ml_train:
        lines.extend([
            "# HELP eligibilite_ml_training_roc_auc ROC-AUC du modele actif lors du dernier entrainement",
            "# TYPE eligibilite_ml_training_roc_auc gauge",
            f"eligibilite_ml_training_roc_auc {ml_train['roc_auc']}",
        ])
    return PlainTextResponse("\n".join(lines) + "\n", media_type="text/plain; version=0.0.4")


@app.get("/monitoring/traces", tags=["Monitoring"])
def get_recent_traces(limit: int = 20):
    """Retourne les dernières traces HTTP (X-Trace-ID, X-Span-ID, latence) pour le diagnostic distribué."""
    return {
        "service": PROJECT_NAME,
        "count": len(_recent_traces[-limit:]),
        "traces": list(reversed(_recent_traces[-limit:])),
    }


@app.post("/predict", response_model=PredictionResponse, tags=["Inférence"])
def predict(order: OrderInput, threshold: float = DEFAULT_THRESHOLD):
    """Prédit l'éligibilité d'une commande unitaire."""
    start = time.perf_counter()
    if _model is None:
        load_model()
        if _model is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Le modèle n'est pas encore entraîné ou chargé.",
            )

    order_dict = order.model_dump()
    result = predict_order_eligibility(order_dict, _model, threshold=threshold)
    result["order_id"] = order.order_id
    latency_ms = (time.perf_counter() - start) * 1000.0
    _record_prediction(result, latency_ms)
    return result


@app.post("/predict/batch", response_model=list[PredictionResponse], tags=["Inférence"])
def predict_batch(request: BatchPredictionRequest):
    """Prédit l'éligibilité pour un lot de commandes."""
    start = time.perf_counter()
    if _model is None:
        load_model()
        if _model is None:
            raise HTTPException(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                detail="Le modèle n'est pas encore entraîné ou chargé.",
            )

    orders_data = [o.model_dump() for o in request.orders]
    df = pd.DataFrame(orders_data)
    result_df = batch_predict_orders(df, _model, threshold=request.threshold)
    per_item_latency = ((time.perf_counter() - start) * 1000.0) / max(len(result_df), 1)

    responses: list[PredictionResponse] = []
    for _, row in result_df.iterrows():
        item = {
            "order_id": row.get("order_id"),
            "express_eligible": bool(row["express_eligible"]),
            "decision": row["decision"],
            "probability": float(row["eligibility_probability"]),
            "model_version": MODEL_VERSION,
            "prediction_timestamp": str(pd.Timestamp.now(tz="UTC")),
        }
        _record_prediction(item, per_item_latency)
        responses.append(PredictionResponse(**item))
    return responses


@app.post("/stream/order", response_model=PredictionResponse, tags=["Temps-Réel (Streaming)"])
async def ingest_realtime_order(order: OrderInput, threshold: float = DEFAULT_THRESHOLD):
    """Reçoit une commande en temps réel, calcule son éligibilité et notifie les logisticiens connectés (SSE)."""
    result = predict(order, threshold=threshold)
    event = {
        **result,
        "delivery_zone": order.delivery_zone,
        "distance_km": order.distance_km,
        "weather": order.weather,
        "notification": (
            f"EXPRESS : Commande {order.order_id or 'N/A'} éligible ({result['probability']*100:.1f}%)"
            if result["express_eligible"]
            else f"STANDARD : Commande {order.order_id or 'N/A'} non éligible ({result['probability']*100:.1f}%)"
        ),
    }
    await _publish_stream_event(event)
    return result


@app.get("/stream/orders", tags=["Temps-Réel (Streaming)"])
async def stream_orders():
    """Flux Server-Sent Events (SSE) envoyant en temps réel les notifications d'éligibilité aux logisticiens."""
    queue: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=100)
    _stream_subscribers.append(queue)

    async def event_generator():
        try:
            for past in _recent_stream_events[-10:]:
                yield f"data: {json.dumps(past, ensure_ascii=False)}\n\n"
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15.0)
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
                except asyncio.TimeoutError:
                    yield ": keep-alive\n\n"
        finally:
            if queue in _stream_subscribers:
                _stream_subscribers.remove(queue)

    return StreamingResponse(event_generator(), media_type="text/event-stream")


@app.get("/logisticien", response_class=HTMLResponse, tags=["Temps-Réel (Streaming)"])
def logisticien_dashboard():
    """Interface web temps-réel (streaming SSE) à destination du logisticien."""
    return """<!DOCTYPE html>
<html lang="fr">
<head>
  <meta charset="UTF-8" />
  <title>Tableau Logisticien – Livraison Express Temps-Réel</title>
  <style>
    body { font-family: system-ui, sans-serif; background: #0f172a; color: #e2e8f0; margin: 0; padding: 24px; }
    h1 { margin-top: 0; color: #38bdf8; }
    .bar { display: flex; gap: 12px; margin-bottom: 18px; align-items: center; }
    button { background: #0ea5e9; color: white; border: none; padding: 10px 16px; border-radius: 8px; cursor: pointer; font-weight: 600; }
    button:hover { background: #0284c7; }
    .status { font-size: 0.9rem; color: #4ade80; }
    .card { background: #1e293b; border-left: 5px solid #64748b; padding: 14px 16px; border-radius: 8px; margin-bottom: 10px; display: flex; justify-content: space-between; align-items: center; }
    .express { border-left-color: #22c55e; }
    .standard { border-left-color: #ef4444; }
    .badge { padding: 4px 10px; border-radius: 999px; font-weight: 700; font-size: 0.85rem; }
    .badge-ok { background: #14532d; color: #86efac; }
    .badge-no { background: #7f1d1d; color: #fca5a5; }
  </style>
</head>
<body>
  <h1>📦 Notifications Logisticien – Flux Temps-Réel</h1>
  <div class="bar">
    <button onclick="simulateOrder()">Simuler l'arrivée d'une commande</button>
    <span class="status" id="status">● Connecté au flux SSE (/stream/orders)</span>
  </div>
  <div id="feed"></div>
  <script>
    const feed = document.getElementById("feed");
    const evtSource = new EventSource("/stream/orders");
    evtSource.onmessage = (e) => {
      const data = JSON.parse(e.data);
      const card = document.createElement("div");
      card.className = "card " + (data.express_eligible ? "express" : "standard");
      card.innerHTML = `
        <div>
          <strong>${data.order_id || "CMD-LIVE"}</strong> — Zone: ${data.delivery_zone} (${data.distance_km} km, météo: ${data.weather})<br/>
          <small>${data.notification} • ${data.prediction_timestamp}</small>
        </div>
        <span class="badge ${data.express_eligible ? "badge-ok" : "badge-no"}">
          ${data.express_eligible ? "EXPRESS ✔" : "STANDARD ✖"} (${(data.probability * 100).toFixed(1)}%)
        </span>`;
      feed.prepend(card);
    };
    async function simulateOrder() {
      const id = "LIVE-" + Math.floor(1000 + Math.random() * 9000);
      const isClose = Math.random() > 0.4;
      await fetch("/stream/order", {
        method: "POST",
        headers: {"Content-Type": "application/json"},
        body: JSON.stringify({
          order_id: id,
          hour: 11,
          day_of_week: 2,
          weekend: 0,
          distance_km: isClose ? 4.2 : 28.5,
          order_value_eur: 79.9,
          weight_kg: isClose ? 2.1 : 18.0,
          stock_available: isClose ? 1 : 0,
          preparation_time_min: isClose ? 12 : 45,
          carrier_capacity: isClose ? 0.9 : 0.25,
          weather: isClose ? "clear" : "snow",
          delivery_zone: isClose ? "centre" : "rural",
          customer_type: isClose ? "business" : "individual"
        })
      });
    }
  </script>
</body>
</html>"""


@app.post("/train", tags=["Entraînement"])
def trigger_training(use_mongo: bool = True, n_rows: int = 5000):
    """Déclenche l'entraînement à la demande sur MongoDB ou sur données synthétiques, puis recharge le modèle."""
    from eligibilite_livraison.training import run_training

    repo = None
    if use_mongo:
        try:
            from eligibilite_livraison.infrastructure.implementation.mongo_order_repository import (
                MongoOrderRepository,
            )

            repo = MongoOrderRepository()
            if not repo.is_connected() or repo.count() == 0:
                repo = None
        except Exception:
            repo = None

    outputs = run_training(n_rows=n_rows, repository=repo)
    load_model()

    return {
        "status": "success",
        "message": "Entraînement terminé avec succès.",
        "mlflow_run_id": outputs["mlflow_run_id"],
        "metrics": outputs["metrics_values"],
        "data_source": "MongoDB" if repo is not None else "Synthetic",
    }
