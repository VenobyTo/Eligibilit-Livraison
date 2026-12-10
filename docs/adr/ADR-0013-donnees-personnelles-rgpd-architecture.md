# ADR-0013 : Identification des données personnelles et prise en compte dans l'architecture (RGPD)

* **Statut** : Accepté
* **Date** : 2026-12-10 (Cours 8)
* **Auteur** : Équipe MLOps / Ingénierie IA
* **Contexte** : Cartographie des données personnelles (PII), conformité RGPD (Règlement UE 2016/679) et AI Act dans l'architecture MLOps

---

## 1. Contexte et Problématique

Le système d'éligibilité à la livraison express traite des données issues des commandes clients de l'ERP (`orders`). Conformément au **RGPD** et aux principes de *Privacy by Design*, nous devons :
1. **Identifier précisément** quelles données transitent dans l'ERP, dans les bases de données et dans le pipeline ML, et déterminer lesquelles constituent des **données à caractère personnel (DCP / PII)** directes ou indirectes ;
2. **Adapter l'architecture technique** pour garantir la minimisation, la pseudonymisation, la sécurité, la transparence et le respect des droits des personnes.

---

## 2. Cartographie & Classification des Données

| Champ / Donnée | Présent dans l'API / Modèle ML ? | Classification RGPD | Analyse & Mesure appliquée |
| :--- | :---: | :--- | :--- |
| **Nom, prénom, email, téléphone, adresse postale exacte** *(ERP)* | ❌ **Non** | **PII directe** | **Exclue en amont** : jamais extraite ni transmise au modèle ML ou à l'API (`OrderInput`). |
| **`order_id`** *(ex. `ERP-00000123`)* | ✅ Oui *(métadonnée, non utilisée comme feature ML)* | **Donnée indirectement identifiante (pseudonymisée)** | Ne permet pas d'identifier une personne sans croisement avec la table clients de l'ERP. Exclue des features d'entraînement (`FEATURE_COLUMNS`). |
| **`customer_type`** *(`individual`, `business`, `standard`, `premium`)* | ✅ Oui | **Catégorie commerciale agrégée** | Non identifiante seule ; vérifiée pour éviter tout biais discriminatoire. |
| **`delivery_zone`, `distance_km`** | ✅ Oui | **Donnée logistique agrégée** | Zone macro (`centre`, `suburb`, `rural`) et distance numérique sans coordonnées GPS exactes du domicile. |
| **`hour`, `day_of_week`, `weekend`, `order_value_eur`, `weight_kg`, `stock_available`, `preparation_time_min`, `carrier_capacity`, `weather`** | ✅ Oui | **Données opérationnelles non personnelles** | Aucune donnée sensible au sens de l'Art. 9 RGPD. |

---

## 3. Options Considérées

| Option | Avantage | Inconvénient |
| :--- | :--- | :--- |
| **A. Ingérer toutes les colonnes brutes de l'ERP (y compris nom/adresse client) dans le pipeline ML** | Aucun filtrage en amont | Violation directe du principe de minimisation (Art. 5 RGPD), risque élevé en cas de fuite de données, complexité pour le droit à l'effacement |
| **B. Privacy by Design : Minimisation stricte + Pseudonymisation + Séparation dev/test/prod + Explicabilité** *(Retenue)* | Conformité RGPD native (Art. 5, 22, 25, 32), surface de risque quasi nulle, aucune donnée réelle en dev/test, modèle transparent et auditable | Nécessite une validation stricte du schéma d'entrée (Pydantic / `REQUIRED_COLUMNS`) |

---

## 4. Décision Retenue et Prise en Compte dans l'Architecture

Nous retenons l'**Option B (Privacy by Design intégrée à chaque couche de l'architecture)** :

1. **Minimisation et Filtrage strict (Art. 5.1.c RGPD)** :
   * Le schéma Pydantic `OrderInput` (`api.py`) et la liste `FEATURE_COLUMNS` (`config.py`) n'acceptent **aucune PII directe** (pas de nom, email, téléphone ni adresse postale).
   * Le champ `order_id` est uniquement un identifiant pseudonymisé de corrélation logistique et n'entre jamais dans les calculs du modèle `scikit-learn`.
2. **Anonymisation par environnement (`dev` / `test` vs `prod`)** :
   * Les environnements `dev` (`docker-compose.yml`), `test` (`docker-compose.test.yml`) et la **CI/CD GitHub Actions** utilisent exclusivement des **données synthétiques générées aléatoirement** (`generate_orders_dataset`) — zéro donnée réelle de production hors de l'environnement `prod`.
3. **Limitation de la durée de conservation (Art. 5.1.e RGPD)** :
   * En exploitant la base analytique **MongoDB** (historique glissant depuis 2023) plutôt que les 10 ans d'archives PostgreSQL (ADR-0006), nous limitons naturellement la rétention des données d'entraînement.
4. **Logs & Observabilité conformes RGPD** :
   * Le formateur JSON (`JsonLogFormatter`, ADR-0010) journalise uniquement les métadonnées techniques (`trace_id`, `method`, `path`, `status_code`, `duration_ms`), jamais le contenu détaillé d'une commande client.
5. **Transparence, Explicabilité et Supervision humaine (Art. 22 RGPD & AI Act)** :
   * Le modèle choisi (`LogisticRegression`) est **interprétable par nature** : les coefficients d'influence sont publiés dans `reports/feature_importance.csv` et documentés dans `artifacts/model_card.json`.
   * La décision est une **aide à la décision** pour le logisticien (notifié sur `/logisticien`) et reste soumise aux règles métier (pas de décision entièrement automatisée produisant un effet juridique défavorable sans recours humain).
6. **Sécurité dès la conception (Art. 32 RGPD)** :
   * Conteneur Docker *rootless* (`USER appuser`), isolation réseau de MongoDB, aucun `.env` dans Git ou Docker, et accès restreints (ADR-0007).

---

## 5. Conséquences

* Le droit à l'effacement (Art. 17 RGPD) reste simple à exécuter : la suppression d'un client dans l'ERP coupe définitivement le lien avec `order_id`, et les poids statistiques agrégés de la régression logistique ne permettent pas de reconstruire les données d'un individu.
* Toute future évolution intégrant une géolocalisation précise (GPS) ou un profilage client individuel nécessitera une Analyse d'Impact (AIPD / DPIA) et une mise à jour de cette ADR (`Superseded by ADR-00XX`).
