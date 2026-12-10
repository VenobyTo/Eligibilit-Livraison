# ADR-0009 : Solution de monitoring (traces)

* **Statut** : Accepté
* **Date** : 2026-12-10 (Cours 7)
* **Auteur** : Équipe MLOps / Ingénierie IA
* **Contexte** : Observabilité – Pilier 2 : Traçage distribué des requêtes de bout en bout

---

## 1. Contexte et Problématique

Lorsqu'une requête client arrive sur l'API (`/predict`, `/predict/batch`, `/stream/order` ou `/train`), elle traverse plusieurs couches (middleware HTTP, validation Pydantic, inférence `scikit-learn`, diffusion SSE ou requête MongoDB). En cas de lenteur ou d'erreur intermittente, les métriques agrégées ne suffisent pas : nous devons pouvoir **suivre le parcours exact d'une requête individuelle** grâce à un identifiant de trace unique (*Trace ID*).

---

## 2. Options Considérées

| Option | Avantage | Inconvénient |
| :--- | :--- | :--- |
| **A. APM Cloud propriétaire (AWS X-Ray / Azure App Insights)** | Intégration native au fournisseur Cloud | Couplage fort à un seul Cloud, non utilisable en local / On-Premise |
| **B. Standard OpenTelemetry / W3C Trace Context (`X-Trace-ID`, `X-Span-ID`) + Collecteur Jaeger / Grafana Tempo** *(Retenue)* | Standard ouvert multi-plateformes, propagation d'en-têtes HTTP standardisée, corrélation directe avec les logs JSON | Nécessite un collecteur (Jaeger/Tempo) en production pour conserver l'historique long terme |
| **C. Pas de traçage distribué** | Aucune surcharge | Débogage très difficile des latences ou incidents sur une requête spécifique |

---

## 3. Décision Retenue

Nous retenons l'**Option B (Middleware de traçage compatible W3C Trace Context / OpenTelemetry avec export vers Jaeger ou Grafana Tempo)**.

### Implémentation dans le projet
* Un middleware FastAPI (`observability_middleware` dans `src/eligibilite_livraison/api.py`) :
  * Lit l'en-tête entrant `X-Trace-ID` (ou génère un UUID hexadécimal 32 caractères conforme W3C) ainsi qu'un `X-Span-ID` (16 caractères).
  * Injecte `X-Trace-ID`, `X-Span-ID` et `X-Process-Time-Ms` dans les en-têtes de chaque réponse HTTP.
  * Enregistre chaque *span* (méthode, chemin, statut HTTP, durée en ms, horodatage UTC) dans un tampon consultable via **`GET /monitoring/traces`**, facilitant le diagnostic immédiat et la corrélation avec les logs structurés.

---

## 4. Conséquences

* Toute erreur côté client ou ERP peut être retrouvée instantanément dans les logs et dans `/monitoring/traces` grâce à l'en-tête `X-Trace-ID` renvoyé dans la réponse.
* Pour un passage à l'échelle multi-microservices, l'export OTLP (`opentelemetry-exporter-otlp`) vers Jaeger ou Grafana Tempo pourra être activé sans modifier le contrat des endpoints.
