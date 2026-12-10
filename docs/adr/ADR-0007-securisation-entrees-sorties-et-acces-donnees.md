# ADR-0007 : Comment sécuriser les entrées, sorties et accès à la donnée

* **Statut** : Accepté
* **Date** : 2026-12-10 (Cours 2)
* **Auteur** : Équipe MLOps / Ingénierie IA
* **Contexte** : Sécurisation complète de l'infrastructure Data / IA (entrées/sorties, accès aux données, secrets et conteneurisation)

---

## 1. Contexte et Problématique

L'application d'éligibilité à la livraison express expose une API REST (`FastAPI`) consommée par les clients/ERP et interroge une base de données analytique (`MongoDB`) contenant les commandes de production. Conformément aux bonnes pratiques de sécurisation d'une infrastructure Data/IA, nous devons protéger :
1. **Les entrées et sorties du système** (exposition réseau, attaques DDoS / abus de requêtes) ;
2. **Les accès à la donnée et à l'API** (authentification, gestion des clés et des rôles) ;
3. **Les secrets et la propriété intellectuelle** (aucune fuite de `.env`, de tokens ou de code source) ;
4. **L'environnement d'exécution conteneurisé** (principe du moindre privilège).

---

## 2. Options Considérées

| Option | Avantage | Inconvénient |
| :--- | :--- | :--- |
| **A. Exposition directe de l'API et de MongoDB sans filtrage** | Mise en place immédiate, aucune couche intermédiaire | Vulnérable aux abus/DDoS, accès non authentifié aux données, risque d'élévation de privilèges (`root`) |
| **B. Architecture Défense en Profondeur (Firewall + Reverse Proxy/API Gateway + Clés d'API/RBAC + Docker Rootless)** *(Retenue)* | Sécurisation multicouche couvrant réseau, applicatif, données et conteneur ; compatible RGPD (Art. 32) | Configuration initiale du Reverse Proxy et gestion du cycle de vie (rotation) des clés |
| **C. Réseau fermé VPN / Air-Gapped total sans exposition HTTP** | Surface d'attaque externe quasi nulle | Impossible d'intégrer facilement des partenaires ou services cloud externes |

---

## 3. Décision Retenue

Nous retenons l'**Option B (Défense en profondeur multicouche)** structurée sur 4 piliers :

1. **Sécurisation des entrées et sorties (Périmètre réseau)** :
   * **Firewall (Pare-feu)** : filtrage strict par IP (whitelist interne), protocoles (TCP uniquement) et ports — **seul le port HTTPS/API (`443` / `8000` interne)** est autorisé ; les ports d'administration (`22` SSH) et de base de données (`27017` MongoDB, `5432` PostgreSQL) ne sont jamais exposés sur Internet.
   * **Reverse Proxy / API Gateway (`nginx` ou Gateway Cloud)** : terminaison TLS/HTTPS et **Rate-limiting** (limitation du débit par client pour prévenir les abus et le scraping du modèle).
2. **Sécurisation de l'accès à la donnée et à l'API** :
   * **Clés d'API (`sk_prod_...`)** liées aux consommateurs avec **date d'expiration** (30 ou 90 jours) et **rotation périodique**.
   * **Contrôle d'accès basé sur les rôles (RBAC)** : `admin` (déclenchement `/train`), `user` (inférence `/predict`, `/logisticien`), `guest` (`/health` uniquement).
   * **Accès Base de données** : authentification dédiée en lecture seule (`read` sur `livraison_express.orders`) + restriction IP au réseau privé Docker.
3. **Gestion des secrets et des variables d'environnement** :
   * **Aucun fichier `.env` ni secret dans Git ou dans l'image Docker** (exclus dans `.gitignore` et `.dockerignore`).
   * Injection exclusive au runtime (`docker run -e ...`, `docker-compose`, secrets GitHub Actions `GITHUB_TOKEN`).
4. **Sécurisation du conteneur Docker** :
   * Exécution **Rootless** (`USER appuser`), build multi-stage supprimant `gcc/g++`, `tests/` et `requirements.txt` de l'image `prod`.

---

## 4. Conséquences

* Les identifiants MongoDB et clés d'API doivent être provisionnés via les variables d'environnement de l'hôte ou un coffre-fort de secrets (Vault / Cloud Secret Manager) en production.
* En cas de passage à une exposition publique multi-clients, l'ajout d'une API Gateway managée (Kong / AWS API Gateway) pourra faire évoluer cette décision (`Status: Superseded by ADR-00XX`).
