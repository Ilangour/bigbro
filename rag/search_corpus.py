"""Invented French conversations and questions for test_search.py: no real data, no real place.
Clean, short, one right answer per question: real speech is harder."""
import random
from datetime import datetime, timedelta

DAY0 = datetime(2026, 10, 1)
# (day, hour, dialogue, {kind: question}); kinds: Q natural, K keywords, A without accents, P reworded
TOPICS = [
(3,9,"alice : bon pour la chaudière le technicien passe jeudi matin il faut quelqu'un à la maison\nSPEAKER_01 : je peux rester jusqu'à dix heures après j'ai la réunion\nalice : d'accord il a dit que c'était sûrement le brûleur à changer dans les trois cents euros pièces et main d'œuvre",
 dict(Q="combien va coûter la réparation du chauffage ?",K="chaudière technicien",A="chaudiere bruleur",P="qui vient réparer le chauffage")),
(5,14,"alice : la réunion avec le fournisseur s'est bien passée ils acceptent de baisser le prix de huit pour cent si on commande avant la fin du mois\nmarc : huit pour cent c'est pas mal on avait demandé dix\nalice : oui mais avec la livraison offerte ça revient au même",
 dict(Q="quelle remise le fournisseur a acceptée ?",K="fournisseur remise",A="reunion fournisseur baisser prix",P="négociation des tarifs d'achat")),
(7,10,"marc : le serveur est encore tombé cette nuit vers trois heures c'est le disque qui est plein\nalice : on avait dit qu'on mettait une alerte\nmarc : oui je m'en occupe aujourd'hui je purge les vieux journaux et je mets l'alerte à quatre-vingts pour cent",
 dict(Q="pourquoi le serveur est tombé en panne ?",K="serveur disque plein",A="serveur tombe cette nuit",P="panne informatique à cause du stockage")),
(9,18,"SPEAKER_02 : pour l'anniversaire de mamie on fait ça au restaurant ou à la maison\nalice : à la maison ce sera plus simple elle fatigue vite je m'occupe du gâteau aux noix et toi tu prends les fleurs\nSPEAKER_02 : ça marche samedi midi alors",
 dict(Q="qui doit apporter les fleurs pour l'anniversaire ?",K="anniversaire mamie gâteau",A="gateau aux noix",P="organisation de la fête de famille")),
(11,8,"alice : j'ai eu les résultats de la prise de sang tout est bon sauf le fer un peu bas\nSPEAKER_01 : il t'a donné quelque chose\nalice : oui des comprimés pendant trois mois et je refais un contrôle en mars",
 dict(Q="qu'est-ce que le médecin a dit pour mes analyses ?",K="prise de sang fer",A="resultats prise de sang controle",P="carence découverte aux examens médicaux")),
(13,11,"julie : pour le stage de Théo il faut que la convention soit signée avant vendredi sinon le lycée refuse\nalice : je l'ai donnée à la direction hier je relance ce matin\njulie : merci il manque aussi l'attestation d'assurance",
 dict(Q="quels papiers manquent pour le stage de Théo ?",K="convention stage Théo",A="convention signee lycee theo",P="document à faire signer pour l'élève")),
(15,16,"marc : j'ai regardé les devis pour la toiture le premier est à douze mille le deuxième à neuf mille cinq mais sans l'isolation\nalice : il faut comparer à périmètre égal demande-lui de rajouter l'isolation\nmarc : je l'appelle demain",
 dict(Q="à combien sont les devis pour la toiture ?",K="devis toiture isolation",A="devis toiture perimetre egal",P="prix des travaux du toit")),
(17,9,"alice : on a décidé qu'on ne recrutait pas avant septembre on garde l'intérimaire jusqu'à l'été\npaul : et si elle part avant\nalice : on verra avec l'agence mais le budget est gelé",
 dict(Q="est-ce qu'on embauche quelqu'un ?",K="recrutement intérimaire",A="interimaire budget gele",P="décision sur les embauches")),
(19,20,"SPEAKER_01 : le contrôle technique de la voiture est à faire avant le vingt et les pneus avant sont limites\nalice : prends rendez-vous au garage de la gare ils font les deux dans la journée\nSPEAKER_01 : ok et je demande pour le bruit au freinage",
 dict(Q="qu'est-ce qu'il faut faire sur la voiture ?",K="contrôle technique pneus",A="controle technique voiture",P="entretien de l'auto chez le mécanicien")),
(21,15,"paul : le client du port veut avancer la livraison au quinze il a un bateau qui part le seize\nalice : on ne peut pas tout livrer le quinze on fait la moitié et le reste la semaine d'après\npaul : je lui propose ça cet après-midi",
 dict(Q="que veut le client du port ?",K="livraison client bateau",A="client port livraison moitie",P="demande d'avancer une commande urgente")),
(23,12,"alice : pour les vacances j'ai trouvé une maison à la mer à côté de Port-Lannec neuf cents euros la semaine\nSPEAKER_01 : c'est quelle semaine\nalice : la deuxième d'août il faut verser trente pour cent avant dimanche",
 dict(Q="où est-ce qu'on part en vacances cet été ?",K="vacances mer maison",A="location port-lannec aout",P="acompte pour la location d'été")),
(25,10,"marc : le mot de passe du wifi des visiteurs a changé il est affiché à l'accueil\npaul : et pour l'imprimante\nmarc : l'imprimante est sur l'autre réseau il faut passer par le câble tant que la mise à jour n'est pas faite",
 dict(Q="comment on se connecte au wifi des visiteurs ?",K="imprimante réseau câble",A="imprimante reseau mise a jour",P="accès internet pour les invités")),
(27,17,"julie : la maîtresse dit que Léa a beaucoup progressé en lecture mais qu'elle bavarde\nalice : comme sa mère\njulie : elle conseille vingt minutes de lecture le soir et de changer de place en classe",
 dict(Q="que dit l'école sur Léa ?",K="maîtresse Léa lecture",A="maitresse lea progresse",P="conseils de l'enseignante pour ma fille")),
(29,9,"paul : on a perdu l'appel d'offres de la mairie on était deuxième sur la note technique\nalice : ils ont dit pourquoi\npaul : le prix ça allait c'est le délai on était à douze semaines l'autre à huit",
 dict(Q="pourquoi on a perdu l'appel d'offres ?",K="appel d'offres mairie délai",A="appel d'offres mairie delai",P="marché public que nous n'avons pas remporté")),
(31,13,"SPEAKER_03 : la recette c'est deux cents grammes de lentilles une carotte un oignon et tu laisses mijoter quarante minutes\nalice : et la saucisse tu la mets quand\nSPEAKER_03 : à la moitié sinon elle éclate",
 dict(Q="combien de temps cuisent les lentilles ?",K="recette lentilles saucisse",A="recette lentilles moitie",P="plat mijoté avec des légumes secs")),
(33,11,"marc : l'assurance rembourse le dégât des eaux mais il y a deux cent cinquante euros de franchise\nalice : et le parquet\nmarc : le parquet est compris l'expert passe le six il faut garder les photos et les factures",
 dict(Q="est-ce que l'assurance paie pour le parquet ?",K="dégât des eaux franchise",A="degat des eaux expert",P="indemnisation après l'inondation")),
(35,15,"alice : pour le nouveau logo on part sur le bleu foncé sans le slogan\njulie : le graphiste veut une réponse ce soir\nalice : dis-lui oui pour la version deux et qu'il envoie les fichiers pour l'imprimeur",
 dict(Q="quelle version du logo a été choisie ?",K="logo graphiste bleu",A="logo bleu fonce imprimeur",P="validation de l'identité visuelle")),
(37,19,"SPEAKER_01 : papa veut vendre l'appartement de Sauvelane il en demande cent quarante mille\nalice : c'est trop cher l'agence l'a estimé à cent vingt\nSPEAKER_01 : il ne veut rien entendre il attend le printemps",
 dict(Q="à combien est estimé l'appartement de Sauvelane ?",K="vendre appartement Sauvelane",A="appartement sauvelane estime agence",P="bien immobilier que mon père cède")),
(39,8,"paul : je serai absent du dix au quatorze c'est Marc qui prend les appels\nalice : et la paie\npaul : la paie est prête il reste à valider les heures supplémentaires de l'équipe du matin",
 dict(Q="qui remplace Paul pendant son absence ?",K="paie heures supplémentaires",A="paie heures supplementaires equipe",P="congés d'un collègue et remplacement")),
(41,14,"alice : le dentiste propose une couronne à sept cents euros la mutuelle en prend quatre cents\nSPEAKER_02 : demande un deuxième avis\nalice : j'ai rendez-vous le trois avec celui de la rue du Lavoir",
 dict(Q="combien reste à payer pour la couronne ?",K="dentiste couronne mutuelle",A="deuxieme avis dentiste",P="soin des dents et remboursement santé")),
(43,10,"marc : on arrête l'abonnement au logiciel de planning personne ne l'utilise ça fait quarante euros par mois\nalice : attends que julie exporte l'historique\nmarc : ok on coupe à la fin du trimestre",
 dict(Q="quel abonnement on doit arrêter ?",K="abonnement logiciel planning",A="logiciel planning exporter historique",P="résilier un outil inutilisé")),
(45,18,"SPEAKER_01 : le chien boite depuis hier de la patte arrière\nalice : appelle la vétérinaire elle consulte jusqu'à dix-neuf heures\nSPEAKER_01 : la dernière fois c'était une épine elle avait donné un anti-inflammatoire",
 dict(Q="qu'est-ce qu'il a le chien ?",K="chien vétérinaire patte",A="veterinaire patte arriere epine",P="animal blessé à soigner")),
(47,16,"paul : la formation sécurité est obligatoire pour toute l'équipe il y a une session le vingt-deux\njulie : ça dure combien\npaul : une journée et il faut apporter les chaussures et le casque",
 dict(Q="quand a lieu la formation sécurité ?",K="formation sécurité casque",A="formation securite session",P="équipement à prendre pour la journée d'apprentissage")),
(49,12,"alice : j'ai promis à Nadia de lui envoyer le contrat relu avant mardi\nmarc : tu as vu la clause de résiliation\nalice : oui trois mois de préavis c'est trop je propose un mois",
 dict(Q="qu'est-ce que j'ai promis à Nadia ?",K="contrat clause résiliation Nadia",A="clause resiliation preavis",P="document juridique à corriger et transmettre")),
(51,9,"julie : le stock de cartons est presque vide il en reste deux palettes\nalice : commande-en six et prends les renforcés les autres s'écrasent\njulie : le délai est de dix jours",
 dict(Q="combien de cartons il faut commander ?",K="stock cartons palettes",A="cartons renforces delai",P="réapprovisionner les emballages")),
(53,21,"SPEAKER_02 : tu devrais lire le livre sur les phares c'est l'histoire d'un gardien seul pendant l'hiver\nalice : c'est de qui\nSPEAKER_02 : je ne sais plus je te le prête dimanche",
 dict(Q="quel livre on m'a conseillé ?",K="livre phares gardien",A="livre gardien prete dimanche",P="recommandation de lecture")),
(55,11,"marc : le chantier de la rue des Tilleuls a pris deux semaines de retard à cause de la pluie\nalice : le client est au courant\nmarc : je lui ai dit il demande une pénalité mais l'intempérie n'est pas dans le contrat",
 dict(Q="pourquoi le chantier est en retard ?",K="chantier retard pluie",A="penalite retard intemperie",P="travaux décalés par la météo")),
(57,17,"alice : maman a rendez-vous chez le cardiologue mardi à quinze heures il faut l'accompagner\nSPEAKER_01 : je peux y aller elle doit prendre sa carte et l'ordonnance\nalice : et la liste des médicaments",
 dict(Q="quand est le rendez-vous de maman chez le cardiologue ?",K="cardiologue ordonnance maman",A="medicaments maman rendez-vous",P="emmener ma mère chez le spécialiste du cœur")),
(59,10,"paul : la banque refuse le prêt sauf si on apporte vingt pour cent\nalice : on a quinze\npaul : on peut étaler sur sept ans au lieu de cinq ou demander à l'autre banque ils sont à trois virgule deux",
 dict(Q="quelle condition la banque a posée pour le prêt ?",K="banque prêt apport",A="pret banque sept ans",P="financement refusé faute de fonds propres")),
(61,15,"julie : les inscriptions au club de voile ferment le trente il faut un certificat médical\nalice : Théo l'a déjà pour le judo\njulie : ça marche s'il a moins de six mois",
 dict(Q="que faut-il pour inscrire Théo à la voile ?",K="club voile certificat",A="inscriptions voile certificat medical",P="activité nautique de mon fils")),
]
# Same topic on several days: the right answer depends on the time in the question.
WEEKLY = [(d, 9, f"alice : point sur le projet Horizon {x}\nmarc : {y}") for d, x, y in [
 (2,"on commence les maquettes","je prépare l'écran d'accueil"),(16,"les maquettes sont validées","je passe au développement"),
 (30,"le développement avance","il manque l'écran des paramètres"),(44,"les essais commencent","trois bogues trouvés sur l'envoi"),
 (58,"la mise en ligne est décalée d'une semaine","il faut corriger l'envoi avant")]]
SMALL_TALK = """on mange quoi à midi|je ne sais pas on verra|il fait froid ce matin|tu as vu le match hier soir|non j'étais trop fatigué|attends je cherche mes clés|c'est bon je les ai|tu peux fermer la porte s'il te plaît|le café est prêt|merci beaucoup|on se rappelle plus tard|je suis dans la voiture là|il y a du monde sur la route|oui oui je t'écoute|qu'est-ce que tu disais|rien de grave|on en reparle demain|c'est pas possible ça|franchement je ne comprends pas|bon allez on y va|tu as pris le pain|il en reste un peu|je passe au magasin ce soir|il faut que je rappelle quelqu'un|j'ai pas entendu le téléphone|ça sonne occupé|la réunion commence dans cinq minutes|on est en retard|le client a rappelé ce matin|je lui réponds cet après-midi|tu m'envoies le document|je l'ai mis dans le dossier|la voiture fait un bruit bizarre|on ira au garage un jour|le prix a encore augmenté|c'est cher pour ce que c'est|il pleut encore|on annule la promenade|les enfants sont couchés|ils ont fini leurs devoirs|le train a dix minutes de retard|je prends le suivant|comment ça s'est passé|ça va et toi|un peu mal à la tête|prends un cachet|la maison est en désordre|on range ce week-end|j'ai regardé une série|c'était pas terrible|il faut commander à manger|pizza ou sushi|le serveur est lent aujourd'hui|redémarre ton ordinateur|je n'ai plus de batterie|passe-moi le chargeur|le rendez-vous est déplacé|à quelle heure alors|le projet avance doucement|on fait le point lundi|le contrat est sur ton bureau|je le signe tout à l'heure|la livraison est arrivée|il manque un carton|l'école a appelé|c'est pour la sortie|je dois passer à la banque|elle ferme à midi|le médecin est en vacances|on prendra un autre rendez-vous""".split("|")


def build(noise=3000, seed=1):
    """[(name, start, [(speaker, text)])]: the topics, the weekly ones, then small talk."""
    r = random.Random(seed)
    at = lambda day, hour: DAY0 + timedelta(days=day, hours=hour)
    lines = lambda text: [tuple(line.split(" : ", 1)) for line in text.split("\n")]
    out = [(f"t{i}", at(d, h), lines(text)) for i, (d, h, text, _) in enumerate(TOPICS)]
    out += [(f"w{i}", at(d, h), lines(text)) for i, (d, h, text) in enumerate(WEEKLY)]
    for i in range(noise):
        day, hour = r.randint(1, 62), r.randint(7, 22)
        out.append((f"n{i}", at(day, hour), [
            (r.choice(["alice", "SPEAKER_01", "marc", "paul", "julie", "unknown"]), " ".join(r.sample(SMALL_TALK, r.randint(2, 4))))
            for _ in range(r.randint(2, 4))]))
    return out


QUESTIONS = [(kind, q, f"t{i}") for i, (*_, questions) in enumerate(TOPICS) for kind, q in questions.items()]
