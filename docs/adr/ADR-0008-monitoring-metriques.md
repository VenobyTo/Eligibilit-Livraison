# ADR-0008 : Solution de monitoring (métriques)

* **Statut** : Accepté
* **Date** : 2026-12-10 (Cours 7)
* **Auteur** : Équipe MLOps / Ingénierie IA
* **Contexte** : Observabilité – Pilier 1 : Collecte et visualisation des métriques système et applicatives

---

## 1. Contexte et Problématique

En production, nous devons mesurer en continu l'état de santé et la performance opérationnelle du microservice FastAPI (nombre de requêtes, taux d'erreurs HTTP `4xx/5xx`, latence d'inférence en millisecondes, temps de disponibilité `uptime`, connexions SSE actives) afin de détecter rapidement toute dégradation de service ou saturation.

---

## 2. Options Considérées

| Option | Avantage | Inconvénient |
| :--- | :--- | :--- |
| **A. Solution SaaS propriétaire (Datadog / New Relic)** | Clé en main, tableaux de bord riches, alerting intégré | Coût élevé par hôte et par métrique custom, dépendance fournisseur (*vendor lock-in*) |
| **B. Endpoint `/metrics` natif au format Prometheus + Scraping Prometheus + Grafana** *(Retenue)* | Standard open-source de l'industrie (CNCF), coût d'infrastructure minimal, 100 % portable On-Premise ou Cloud, intégration directe avec Docker Compose | Nécessite de maintenir le conteneur Prometheus/Grafana en production |
| **C. Aucune collecte structurée (lecture manuelle des logs)** | Zéro développement | Impossible de calculer des agrégats (latence moyenne, taux d'erreur) ou de configurer des alertes automatiques |

---

## 3. Décision Retenue

Nous retenons l'**Option B (Exposition Prometheus native + JSON `/metrics` dans FastAPI, couplée à Prometheus & Grafana)**.

### Implémentation dans le projet
* **`GET /metrics`** : vue JSON synthétique combinant les métriques API (`total_requests`, `total_predictions`, `error_count`, `avg_latency_ms`, `active_stream_subscribers`) et les métriques ML.
* **`GET /metrics/prometheus`** : exposition standard au format texte Prometheus (`text/plain; version=0.0.4`) avec compteurs (`eligibilite_http_requests_total`, `eligibilite_predictions_total`, `eligibilite_http_errors_total`) et jauges (`eligibilite_avg_latency_ms`, `eligibilite_model_loaded`, `eligibilite_uptime_seconds`), prête à être scrapée toutes les 15 secondes par Prometheus et affichée dans Grafana.

---

## 4. Conséquences

* Chaque appel HTTP est chronométré automatiquement par un middleware FastAPI sans alourdir le temps de réponse (`< 0,2 ms` de surcharge).
* Les métriques en mémoire sont réinitialisées au redémarrage d'un conteneur ; Prometheus assure leur persistance temporelle (*Time-Series Database*) et l'alerting (Alertmanager).
