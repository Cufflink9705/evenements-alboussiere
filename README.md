# Événements autour d'Alboussière

Calendrier public des événements sélectionnés autour d'Alboussière (Ardèche).

## Calendrier Apple

Une fois GitHub Pages activé, le flux sera disponible à :

https://Cufflink9705.github.io/evenements-alboussiere/evenements.ics

Il peut être ajouté à Apple Calendrier comme calendrier par abonnement.

### Ajouter un événement individuel sur Mac

Sur la page Agenda, le bouton **Ajouter à mon calendrier** télécharge un fichier \`.ics\` portant le nom de l’événement. Sur macOS, ouvre ce fichier téléchargé (double-clic) : l’app Calendrier affiche alors son interface d’ajout/import, à confirmer par l’utilisateur. Le site ne peut pas forcer le lancement direct de l’application native depuis tous les navigateurs, mais le fichier est au format iCalendar standard et reste compatible avec Calendrier sur Mac, iPhone et les autres agendas prenant en charge \`.ics\`.

## Périmètre de la veille

- Centre : Alboussière (07440), Ardèche.
- Rayon principal : 75 km.
- Extension 75–100 km : événements intéressants.
- Extension 100–150 km : uniquement événements exceptionnels.
- Horizon publié : 60 jours.
- Catégories : VTT/VTTAE/enduro, randonnées, sports mécaniques et compétitions sportives, sports de combat et nautiques, nature, culture, fêtes, brocantes/bourses, patrimoine, famille, mobilité, conférences et activités gratuites ou peu coûteuses.
- Exclusions : vélo de route, cyclotourisme, Gravel, trail, course à pied, sports collectifs, événements commerciaux ordinaires, doublons et événements non datés/non publiés.

## Actualisation automatique

Le workflow GitHub Actions \`.github/workflows/pages.yml\` lance la veille chaque jour à **06:00, heure de Paris** (heure d’été et heure d’hiver prises en compte).

Le script \`.github/scripts/refresh_calendar.py\` :
1. consulte les agendas publics locaux (Valence-Romans Tourisme, Théâtre de Privas, Ardèche Guide, Ardèche Grand Air, Ardèche Hautes Vallées, Drôme C'est ma nature, Vallée de la Drôme, Sport-Nature VTT et Pays de Lamastre) ;
2. complète cette collecte par des recherches RSS ciblées ;
3. n'ajoute que les fiches structurées comportant une date, un lieu et une URL source, après filtrage de date et de distance ;
4. conserve les événements déjà vérifiés tant qu'ils sont dans la fenêtre de 60 jours, retire les événements terminés et élimine les doublons ;
5. régénère \`evenements-web.ics\`, \`evenements.ics\`, \`nouveautes.json\`, \`config.json\` et le rapport \`veille.json\` ;
6. publie les fichiers sur GitHub Pages avec trois tentatives de déploiement utilisant un seul artefact non ambigu.

Le rapport \`veille.json\` conserve le résultat de chaque source et le nombre d'événements découverts. En cas de collecte trop incomplète, le workflow échoue et n'écrase pas le calendrier par un résultat vide ou douteux.

**Limite de couverture :** la collecte automatique dépend de l'accessibilité des sites et de la présence de données structurées (Schema.org Event) sur les fiches. Les événements publiés sur des pages sans date/lieu exploitables peuvent ne pas être importés automatiquement ; les sources originales doivent rester consultées pour les annonces importantes.

Le calendrier public \`evenements-web.ics\` contient toutes les catégories retenues ; \`evenements.ics\` ne contient que les événements VTT/VTTAE/enduro/endurando/XC/DH. Les événements passés sont retirés à chaque actualisation réussie.

Les annonces Rammstein en France et les dates du Buffet du Canon Français restent dans la veille spéciale \`surveillance.json\`, séparée de la veille événementielle locale.
