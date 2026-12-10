# ADR-0011 : Solution de monitoring (performance du Machine Learning)

* **Statut** : Accepté
* **Date** : 2026-12-10 (Cours 7)
* **Auteur** : Équipe MLOps / Ingénierie IA
* **Contexte** : Observabilité – Pilier 4 : Suivi de la qualité du modèle ML en entraînement (offline) et en production (online / drift)

---

## 1. Contexte et Problématique

Contrairement à une API logicielle classique, un modèle de Machine Learning peut continuer à répondre `200 OK` en moins de 10 ms tout en produisant des prédictions **silencieusement dégradées** (à cause d'un *Data Drift* sur les features ERP, d'un *Concept Drift* lié aux conditions météo/transporteurs, ou d'une dérive du taux d'éligibilité). Nous devons monitorer la performance ML sur deux horizons :
1. **Offline (à chaque ré-entraînement orchestré)** : suivre l'évolution des métriques et bloquer toute régression avant mise en production.
2. **Online (en inférence temps réel)** : surveiller la distribution des prédictions et détecter les dérives (*Prediction Drift* et baisse de confiance).

---

## 2. Options Considérées

| Option | Avantage | Inconvénient |
| :--- | :--- | :--- |
| **A. Plateforme SaaS ML Monitoring (Arize AI / WhyLabs / Fiddler)** | Détection de drift avancée clé en main, UI dédiée | Coût SaaS élevé, export des distributions de données vers un tiers externe |
| **B. Monitoring Hybride Open-Source : MLflow + Model Quality Gate (offline) + Indicateurs de dérive temps-réel exposés sur `/metrics` & Prometheus (online)** *(Retenue)* | 100 % open-source et souverain (données restent On-Premise), zéro surcoût, unifié avec Prometheus/Grafana et déjà intégré à l'orchestrateur | Rapports statistiques de drift multivariés moins poussés qu'Evidently/Arize (ajoutables ultérieurement en batch) |
| **C. Évaluation manuelle ponctuelle dans un Notebook** | Simple au tout début | Aucune alerte automatique, détection trop tardive d'une dégradation en production |

---

## 3. Décision Retenue

Nous retenons l'**Option B (MLflow + Quality Gate offline + Monitoring de dérive online exposé dans `/metrics` et `/metrics/prometheus`)**.

### Implémentation dans le projet
1. **Suivi Offline (Entraînement & Validation)** :
   * **MLflow** (`mlflow.db`) trace chaque run de l'orchestrateur (hyperparamètres, `accuracy`, `precision`, `recall`, `f1_score`, `roc_auc`, nombre de lignes, source de données).
   * **Model Quality Gate** dans `orchestrator.py` : empêche automatiquement l'écrasement du modèle en production si `accuracy < 0.65` ou `roc_auc < 0.70`.
2. **Suivi Online (Inférence & Détection de Drift)** :
   * `GET /metrics` et `GET /metrics/prometheus` exposent en temps réel :
     * Les métriques de référence du modèle actif (`accuracy`, `precision`, `recall`, `f1_score`, `roc_auc`).
     * Le taux d'éligibilité observé en production (`express_rate`), la probabilité moyenne prédite (`avg_predicted_probability`) et le taux de prédictions incertaines (`low_confidence_rate`, où `0.40 <= p <= 0.60`).
     * Un indicateur automatique **`drift_alert`** qui passe à `true` (et est exposé en jauge Prometheus `eligibilite_ml_drift_alert`) si la distribution des prédictions s'écarte anormalement de la plage attendue, signalant qu'un ré-entraînement orchestré doit être déclenché.

---

## 4. Conséquences

* Toute dégradation de la qualité du modèle lors d'un ré-entraînement est bloquée avant la production (Quality Gate), et toute dérive en production est visible dans Grafana/Prometheus via `eligibilite_ml_drift_alert` et `eligibilite_ml_express_rate`.
* Si le volume de données augmente fortement, un job batch **Evidently AI** pourra être ajouté dans `orchestrator.py` pour calculer un *Data Drift* colonne par colonne (`Superseded by ADR-00XX`).
