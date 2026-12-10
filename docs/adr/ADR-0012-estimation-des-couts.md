# ADR-0012 : Estimation des coûts (FinOps)

* **Statut** : Accepté
* **Date** : 2026-12-10 (Cours 8)
* **Auteur** : Équipe MLOps / Ingénierie IA
* **Contexte** : Évaluation budgétaire (CAPEX / OPEX) de l'infrastructure d'entraînement, de stockage, d'inférence API et d'observabilité en production

---

## 1. Contexte et Problématique

Avant de valider la mise en production auprès de la direction technique (DSI) et du responsable produit, nous devons estimer de manière réaliste les **coûts récurrents mensuels et annuels** de notre architecture d'éligibilité à la livraison express (API FastAPI, base analytique MongoDB, orchestrateur d'entraînement batch, suivi MLflow, CI/CD GitHub Actions, registre Docker GHCR et stack d'observabilité) et comparer les options d'hébergement.

### Hypothèses de dimensionnement
* **Modèle ML** : Régression logistique `scikit-learn` (`express_delivery_model.joblib` ≈ 5 Ko), inférence CPU pure (`< 10 ms` / requête), aucune carte GPU requise.
* **Charge estimée** : ~10 000 à 100 000 prédictions/mois + 1 ré-entraînement orchestré par jour (~15 s CPU sur quelques milliers à dizaines de milliers de commandes).
* **Stockage** : Base analytique MongoDB (< 5 Go pour 3 ans d'historique commandes), artefacts ML + MLflow (< 500 Mo), image Docker compressée (~233 Mo).

---

## 2. Options Considérées

| Option | Coût mensuel estimé | Avantage | Inconvénient |
| :--- | :---: | :--- | :--- |
| **A. Architecture Hybride On-Premise Conteneurisée + CI/CD Cloud GitHub** *(Retenue)* | **~35 € / mois** *(~420 € / an)* | Coût minimal (mutualisation serveur interne + GitHub Actions / GHCR gratuits sur dépôt public), zéro frais d'egress réseau ERP, souveraineté des données | Maintenance matérielle et disponibilité assurées par l'infrastructure interne |
| **B. Full Cloud Managé (GCP Cloud Run / AWS ECS Fargate + MongoDB Atlas M10 + Object Storage)** | **~85 – 95 € / mois** *(~1 080 € / an)* | Haute disponibilité managée, auto-scaling natif, aucune administration serveur | Coût OPEX récurrent plus élevé + nécessité d'un tunnel VPN/réplication sécurisée vers l'ERP interne |
| **C. Cluster Kubernetes Managé (EKS / GKE / AKS) + Plateforme MLOps SaaS (Datadog + SageMaker)** | **~450 – 800 € / mois** *(> 5 400 € / an)* | Scalabilité industrielle massive, fonctionnalités managées avancées | Surdimensionnement massif (*over-engineering*) sans ROI pour une régression logistique légère |

---

## 3. Détail de l'Estimation Budgétaire (Poste par Poste)

| Poste d'infrastructure | Option A : On-Premise Conteneurisé (Retenue) | Option B : Cloud Managé (Évolution cible) |
| :--- | :---: | :---: |
| **Compute API (0,5 vCPU / 1 Go RAM, 24/7)** | ~20 €/mois *(quote-part VM interne)* | ~18 – 25 €/mois *(Cloud Run / ECS Fargate)* |
| **Orchestrateur Batch (1 run / jour, ~15 s)** | 0 € *(même hôte Docker)* | ~1 – 3 €/mois *(Cloud Run Jobs / Lambda)* |
| **Base de données Analytique (MongoDB 8)** | ~15 €/mois *(infra ERP existante)* | ~55 €/mois *(MongoDB Atlas M10)* |
| **Stockage Artefacts & MLflow (< 1 Go)** | 0 € *(volume local sauvegardé)* | ~2 €/mois *(AWS S3 / GCS)* |
| **Observabilité (Prometheus + Grafana + Loki)** | 0 € *(stack open-source self-hosted)* | ~5 – 10 €/mois *(CloudWatch / Grafana Cloud Free)* |
| **CI/CD & Registre Docker (`ghcr.io`)** | **0 €** *(GitHub Actions + GHCR)* | **0 €** *(GitHub Actions + GHCR)* |
| **TOTAL MENSUEL / ANNUEL** | **~35 € / mois (~420 € / an)** | **~81 – 95 € / mois (~1 050 € / an)** |

---

## 4. Décision Retenue

Nous retenons l'**Option A (On-Premise Conteneurisé + CI/CD Cloud GitHub)** pour la phase de mise en production initiale (~35 €/mois), avec un passage transparent prévu vers l'**Option B (Cloud Managé ~85 €/mois)** si la charge dépasse 100 req/s ou si l'entreprise migre son ERP dans le Cloud.

---

## 5. Conséquences

* **Maîtrise FinOps** : L'utilisation d'un modèle léger (`LogisticRegression` sur CPU) et d'outils open-source (`MLflow`, `Prometheus`, `Grafana`, `Loki`) évite tout coût GPU ou licence SaaS propriétaire.
* **Réversibilité budgétaire** : Grâce au respect du standard OCI (image sur `ghcr.io`) et des principes *12-Factor App*, la bascule vers l'Option B ne nécessite aucun redéveloppement applicatif. Cette ADR sera marquée `Status: Superseded by ADR-00XX` en cas de migration vers le Cloud managé.
