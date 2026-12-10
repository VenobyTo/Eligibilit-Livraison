# ADR-0010 : Solution de monitoring (logs)

* **Statut** : Accepté
* **Date** : 2026-12-10 (Cours 7)
* **Auteur** : Équipe MLOps / Ingénierie IA
* **Contexte** : Observabilité – Pilier 3 : Journalisation structurée et centralisation des logs

---

## 1. Contexte et Problématique

Dans un environnement conteneurisé (Docker / Docker Compose), écrire des logs dans des fichiers locaux au conteneur est un anti-pattern (perte des logs à la suppression du conteneur, saturation disque) et les logs en texte libre sont difficiles à filtrer automatiquement. Nous devons adopter une stratégie de journalisation structurée, exploitable par un agrégateur centralisé tout en respectant le RGPD (aucune donnée personnelle sensible loguée).

---

## 2. Options Considérées

| Option | Avantage | Inconvénient |
| :--- | :--- | :--- |
| **A. Fichiers texte locaux dans le conteneur (`app.log`)** | Familier sur serveur traditionnel | Anti-pattern Docker (logs perdus si le conteneur redémarre), gestion manuelle de la rotation (`logrotate`) |
| **B. Stack Elastic (ELK : Elasticsearch + Logstash + Kibana)** | Recherche plein texte très puissante | Consommation RAM/CPU très élevée (plusieurs Go de RAM pour Elasticsearch) |
| **C. Logs structurés JSON sur `stdout` (12-Factor App) + Agrégation Grafana Loki / Promtail** *(Retenue)* | Empreinte mémoire très faible, unifié dans Grafana avec les métriques Prometheus et les traces Tempo, filtrage natif par champs JSON (`level`, `trace_id`, `path`, `status_code`) | Moins adapté à l'indexation plein texte massive qu'Elasticsearch (non nécessaire ici) |

---

## 3. Décision Retenue

Nous retenons l'**Option C (Journalisation structurée au format JSON sur `stdout`, prête pour Promtail + Grafana Loki)**.

### Implémentation dans le projet
* Un formateur JSON dédié (`JsonLogFormatter` dans `src/eligibilite_livraison/api.py`) émet chaque événement applicatif et HTTP sur une seule ligne JSON vers `stdout`, incluant :
  * `timestamp` (ISO-8601 UTC), `level`, `service` (`eligibilite-livraison-express`), `logger`, `message`, et les champs structurés (`trace_id`, `method`, `path`, `status_code`, `duration_ms`).
* Conformité RGPD : les payloads bruts ou identifiants personnels ne sont jamais journalisés ; seul l'`order_id` pseudonymisé et les métadonnées techniques apparaissent.

---

## 4. Conséquences

* Les logs sont immédiatement consultables via `docker logs livraison-api-prod` et directement ingérables par **Promtail → Grafana Loki** (ou AWS CloudWatch / GCP Cloud Logging en cas de migration Cloud) sans modifier le code Python.
* La présence systématique du `trace_id` dans chaque log JSON assure le lien direct entre **Logs (ADR-0010)**, **Traces (ADR-0009)** et **Métriques (ADR-0008)**.
