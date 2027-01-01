# Vérification finale GitHub Pages — 1er janvier 2027

Fuseau : Europe/Paris

- 06:01:22 — PAGES_CHECK_END : workflow `publish-data.yml` run `53091759983` terminé avec succès.
- Commit déclencheur : `6f72d0cd0b63b93a75b792170a408c52220b8d36`.
- Validation des données : succès.
- Configuration Pages : succès.
- Préparation du site : succès.
- Déploiement : succès.
- Vérification du site publié par le workflow : succès.
- URL Pages déclarée par l'environnement GitHub Actions : https://cufflink9705.github.io/evenements-alboussiere/
- Contrôle manuel complémentaire du navigateur : non disponible, l'ouverture directe de l'URL par l'outil web a retourné une erreur d'accès.
- Le premier workflow, run `53091718594`, a échoué avant déploiement avec `ValueError: actualites.json: article hors fenêtre des 24 heures`. L'article expiré a ensuite été retiré du JSON ; le second workflow a validé et déployé les données corrigées.
