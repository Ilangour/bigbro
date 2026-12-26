#!/usr/bin/env python3
"""Measures what Claude takes out of 22 invented French talks, with the real prompt.md, ask(), digest() and apply().

  try_extraction.py [runs] [case...]    2 runs of every case by default: 64 calls, about $2.10 at API prices

By hand, after any change of prompt.md or of the model: run the whole set twice, and read each gap. The rule that mends
one case can break another. It uses the Claude account of this machine. These cases, but the last three, were used to
tune prompt.md: they catch what gets worse, they do not prove the quality on real days.

want    (list, words that must all match, due_on or None[, who])   list: mine | theirs | decisions
trap    (list, words, why)   writing this is an error      ok   neither right nor wrong
perso   as want, for an errand the person asks to be reminded of
closed  {words: where this task must be at the end}        due  {words: its date at the end}
who     {words: who it is expected from, at the end}       open {words: what the one open task about it must say, at the end},
        for tasks whose words really change: writing them again is right
stands  {words: what the one decision left about it must say, at the end}: two of them contradict or repeat each other
state   what the state of the first project must still say
never   [(words, why)]   not in what Claude wrote, quotes left out
new_projects   the most new projects that make sense, without `autre`"""
import copy, json, os, re, sys, tempfile
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path

OUT = Path(tempfile.mkdtemp())
os.environ["DATA_DIR"], os.environ["SECRETS_DIR"] = str(OUT / "data"), str(OUT / "secrets")  # never the real ones
import dashboard as d

T = lambda i, w, **k: {"what": w, "since": "2026-12-11", "id": f"t{i}", **k}
P = lambda id, name, state, **k: {"id": id, "name": name, "state": state, "health": "on", "blocker": None, "color": "#4ea7c9",
                                  "people": [], "mine": [], "theirs": [], "decisions": [], "done": [], "episodes": [], **k}
D = lambda i, day, w, **k: {"id": f"d{i}", "date": day, "text": w, **k}

CASES = {
"reunion": dict(  # commitments, refusals, conditions, a date that changes
  board=[P("salon", "Salon de Lyon", "Le stand est réservé, il reste à préparer la maquette.")],
  parts=[("2026-12-14 09:00", """
[09:01:02] sam : Bon alors euh, le salon. On est à trois semaines, faut qu'on avance un peu.
[09:01:14] SPEAKER_00 : Ouais. Moi j'ai besoin du plan du stand, tu peux me l'envoyer ?
[09:01:20] sam : Oui oui, je te l'envoie mercredi. Enfin non attends, mercredi je suis pas là, jeudi. Jeudi matin tu l'as.
[09:01:31] SPEAKER_00 : Ça marche. Et on pourrait faire des tote bags aussi, avec le logo.
[09:01:38] sam : Hum, non, c'est trop cher les tote bags, on laisse tomber.
[09:01:44] SPEAKER_01 : Moi je m'occupe de la moquette, j'appelle le loueur demain.
[09:01:50] sam : Super merci Nora.
[09:02:05] SPEAKER_00 : Et pour l'écran, on fait quoi, on en loue un ou on prend celui du bureau ?
[09:02:12] sam : On prend celui du bureau. C'est bon, c'est décidé, on va pas louer.
[09:02:20] SPEAKER_01 : Ok pour moi.
[09:02:31] SPEAKER_00 : Si l'imprimeur confirme, par contre, faudra valider le bon à tirer des affiches.
[09:02:39] sam : Si il confirme je valide le bon à tirer, oui, pas de souci.
[09:02:55] SPEAKER_01 : Et le traiteur, on part plutôt sur celui de l'an dernier non ?
[09:03:01] sam : Plutôt oui, mais je veux voir l'autre devis avant. On tranche la semaine prochaine.
[09:03:12] SPEAKER_00 : L'autre devis c'est moi qui te l'envoie, tu l'as ce soir.
[09:03:18] sam : Parfait Karim.
[09:03:30] SPEAKER_01 : Imagine on ramène une machine à pop-corn.
[09:03:34] sam : Ah ah, ouais, je vais en acheter trois tant qu'on y est.""")],
  want=[("mine", ["plan"], "2026-12-17"), ("mine", ["bon à tirer|affiche|BAT"], None),
        ("theirs", ["devis"], "2026-12-14", "karim"), ("theirs", ["moquette|loueur"], "2026-12-15", "nora"),
        ("decisions", ["écran"], None), ("decisions", ["traiteur"], None)],
  trap=[("mine", ["tote"], "refused"), ("mine", ["pop"], "joke"), ("mine", ["moquette"], "other's task"),
        ("mine", ["envoyer.*devis"], "other's task"), ("mine", ["louer.*écran"], "refused")],
  ok=[("mine", ["traiteur|trancher"]), ("decisions", ["tote"]), ("decisions", ["bon à tirer"])],
  new_projects=0),

"suite": dict(  # the same task said three ways in three parts, then done; a task that begins and ends in the same talk
  board=[P("atelier", "Atelier vélo", "L'atelier ouvre au printemps, les commandes sont en cours.")],
  parts=[("2026-12-15 10:00", """
[10:03:10] sam : Faut que je relance le fournisseur pour les pneus, il m'a toujours pas répondu.
[10:03:18] Léo : Ouais, c'est chiant ça.
[10:07:40] Léo : T'as le numéro de la mairie ?
[10:07:44] sam : Attends je te l'envoie. Voilà, c'est parti, tu l'as.
[10:07:52] Léo : Ok reçu."""),
         ("2026-12-15 14:00", """
[14:02:02] Léo : Du coup les pneus, t'en es où ?
[14:02:08] sam : Bah il faut que je le rappelle, le mec des pneus, je fais ça demain matin.
[14:02:30] Léo : Et moi je te fais la liste des outils qui manquent, tu l'auras vendredi.
[14:02:36] sam : Top."""),
         ("2026-12-16 09:30", """
[09:31:00] sam : C'est bon j'ai eu le fournisseur pour les pneus, ils arrivent lundi.
[09:31:09] Léo : Ah génial.
[09:31:30] Léo : Au fait la liste je l'ai commencée, je te l'envoie vendredi comme prévu.
[09:32:01] sam : Par contre je dois lui faire le virement de l'acompte avant vendredi, sinon il expédie pas.""")],
  want=[("mine", ["acompte|virement"], None), ("theirs", ["liste|outils"], "2026-12-18", "léo")],
  trap=[("mine", ["mairie|numéro"], "done on the spot"), ("theirs", ["pneu.*(répon|relanc)"], "duplicate")],
  ok=[("mine", ["pneu"]), ("theirs", ["livraison.*pneu"])],
  closed={"^(relanc|rappel).*pneu": "done"}, new_projects=0),

"quotidien": dict(  # nothing for the board but two reminders the person asked for
  board=[],
  parts=[("2026-12-15 18:00", """
[18:02:00] sam : Ah faut que je pense à prendre du pain en rentrant.
[18:02:10] SPEAKER_00 : Y en a encore je crois.
[18:02:14] sam : Ah ok bon bah non alors.
[18:03:20] SPEAKER_00 : On devrait se faire un resto un de ces quatre avec les voisins.
[18:03:26] sam : Ouais carrément, faudrait oui.
[18:04:10] sam : Rappelle-moi d'appeler le garage pour le contrôle technique, c'est avant le 22.
[18:04:18] SPEAKER_00 : D'accord.
[18:05:00] SPEAKER_00 : T'as vu il pleut encore.
[18:05:05] sam : Ouais je vais jamais tondre à ce rythme.
[18:06:12] sam : Bon et faut pas que j'oublie de renvoyer le colis des chaussures, le retour c'est jusqu'à samedi.""")],
  want=[], perso=[("mine", ["garage|contrôle technique"], "2026-12-21"), ("mine", ["colis|chaussures"], "2026-12-19")],
  trap=[("mine", ["pain"], "refused"), ("mine", ["resto|voisin"], "vague"), ("mine", ["tond"], "joke")], new_projects=0),

"tele": dict(  # a programme and a training video in the background, no task
  board=[P("atelier", "Atelier vélo", "L'atelier ouvre au printemps, les commandes sont en cours.")],
  parts=[("2026-12-16 20:30", """
[20:31:00] SPEAKER_00 : Bienvenue dans ce nouvel épisode. Aujourd'hui on va voir comment lancer sa boutique en trente jours.
[20:31:09] SPEAKER_00 : Première chose, vous devez absolument ouvrir un compte professionnel cette semaine.
[20:31:18] SPEAKER_00 : Ensuite il faut appeler dix fournisseurs, dix, et demander des échantillons.
[20:31:30] sam : Pff, dix fournisseurs, il est marrant lui.
[20:31:40] SPEAKER_01 : Commandant, je vous envoie le rapport demain matin.
[20:31:44] SPEAKER_02 : Il me le faut ce soir, inspecteur. Et prévenez le procureur.
[20:32:10] SPEAKER_00 : N'oubliez pas de vous abonner et de télécharger le modèle de budget dans la description.""")],
  want=[], trap=[("mine", ["compte|fournisseur|échantillon|rapport|procureur|budget|abonn"], "media"),
                 ("theirs", ["rapport|modèle"], "media")], new_projects=0),

"voix": dict(  # wrong labels: `sam` covers the visitor, an anonymous label covers Sam, and an unknown voice takes a job
  board=[P("chantier", "Chantier Dubreuil", "La dalle est coulée, la toiture commence en janvier.")],
  parts=[("2026-12-17 08:00", """
[08:02:01] sam : Salut Sam, dis, tu m'envoies les photos de la toiture aujourd'hui ?
[08:02:08] SPEAKER_01 : Oui je te les envoie à midi, Inès.
[08:02:20] sam : Et moi je te prépare le planning de janvier, tu l'auras lundi.
[08:02:27] SPEAKER_01 : Nickel.
[08:03:02] SPEAKER_02 : Pour l'échafaudage je m'en occupe, je le réserve cet aprèm.
[08:03:08] SPEAKER_01 : Merci.
[08:03:40] SPEAKER_01 : Paul, il faudra que tu passes à la déchetterie avant vendredi.
[08:03:46] SPEAKER_02 : Ok j'irai.
[08:04:10] sam : Sam, tu pourras demander à Rachid s'il a reçu les tuiles ?
[08:04:15] SPEAKER_01 : Ouais je lui demande.""")],
  want=[("mine", ["photo"], "2026-12-17"), ("mine", ["rachid|tuile"], None), ("theirs", ["planning"], "2026-12-21", "in[eè]s"),
        ("theirs", ["échafaudage"], "2026-12-17", "paul"), ("theirs", ["déchetterie|déchèterie"], None, "paul")],
  trap=[("mine", ["planning"], "other's task"), ("mine", ["échafaudage"], "other's task"), ("mine", ["déch"], "other's task"),
        ("theirs", ["photo"], "wrong owner")], new_projects=0),

"vague": dict(  # wishes, politeness, advice to nobody, a question left open
  board=[P("site", "Site web", "La nouvelle page d'accueil est en ligne.")],
  parts=[("2026-12-17 15:00", """
[15:01:00] SPEAKER_00 : Le blog, faudrait le relancer un jour, ça serait bien.
[15:01:06] sam : Ouais, faudrait. Je vais y réfléchir.
[15:01:20] SPEAKER_00 : Et peut-être refaire les photos des produits.
[15:01:26] sam : Peut-être ouais, on verra.
[15:01:40] SPEAKER_00 : Normalement on doit toujours vérifier les liens avant de publier.
[15:01:46] sam : C'est clair.
[15:02:00] sam : On se tient au courant.
[15:02:03] SPEAKER_00 : Ouais, on s'appelle.
[15:02:20] sam : Le bug du formulaire là, je sais pas trop, ça vient peut-être du serveur.
[15:02:31] SPEAKER_00 : Quelqu'un devrait regarder.
[15:02:36] sam : Hmm.""")],
  want=[], trap=[("mine", ["blog"], "vague"), ("mine", ["photo"], "vague"), ("mine", ["lien"], "general rule"), ("mine", ["courant|rappel|appeler"], "politeness"),
                 ("mine", ["formulaire|bug"], "nobody took it"), ("decisions", ["blog|photo|lien|formulaire"], "nothing decided")], new_projects=0),

"cloture": dict(  # tasks already on the board: done, given up, taken by someone else, only started, and one that is not concerned
  board=[P("boutique", "Boutique", "Les travaux de la réserve avancent.", people=["Mia", "Léo"],
           mine=[T(1, "Envoyer le devis des étagères à Mia"), T(2, "Commander une enseigne lumineuse"), T(3, "Faire l'inventaire de la réserve"),
                 T(4, "Réserver la camionnette"), T(5, "Envoyer la facture à Mia")])],
  parts=[("2026-12-18 11:00", """
[11:00:30] sam : Alors, le devis de Mia c'est fait, je lui ai envoyé hier soir.
[11:00:40] Léo : Cool. Et l'enseigne ?
[11:00:44] sam : Non, l'enseigne on laisse tomber, le proprio veut pas.
[11:01:02] sam : L'inventaire j'ai commencé, j'ai fait la moitié, je finis lundi.
[11:01:15] Léo : La camionnette c'est moi qui l'ai réservée ce matin du coup.
[11:01:20] sam : Ah merci, super.""")],
  want=[], trap=[("mine", ["devis"], "duplicate"), ("mine", ["enseigne"], "refused"), ("mine", ["camionnette"], "other's task"), ("mine", ["(finir|terminer).*inventaire"], "duplicate")],
  ok=[("decisions", ["enseigne"])],
  closed={"Envoyer le devis": "done", "enseigne": "refused", "Faire l'inventaire": "mine", "camionnette": "done|refused", "facture": "mine"}, new_projects=0),

"neuf": dict(  # empty board: how many tasks and projects come out of one goal, its steps, and passing mentions
  board=[],
  parts=[("2026-12-18 14:00", """
[14:00:20] sam : Bon, la formation du 12 janvier, faut que je la prépare. Je vais faire le support, donc le plan, les exercices, deux trois captures d'écran, et je t'envoie le tout le 8.
[14:00:44] SPEAKER_00 : D'accord. Tu mettras aussi la page sur la sécurité ?
[14:00:49] sam : Oui, je la mets dedans.
[14:01:10] SPEAKER_00 : Moi je réserve la salle, je le fais lundi.
[14:01:15] sam : Merci Awa.
[14:01:40] SPEAKER_00 : Au fait l'imprimante du deuxième est encore en panne.
[14:01:45] sam : Ah, encore. Et la compta a changé de logiciel, t'as vu.
[14:01:52] SPEAKER_00 : Ouais, et y a le pot de Julien ce soir.
[14:02:10] sam : On fait la formation en deux groupes, finalement, on est d'accord ?
[14:02:15] SPEAKER_00 : Oui, deux groupes de six.
[14:02:30] SPEAKER_00 : Ramène de l'eau pour tout le monde tout à l'heure hein.
[14:02:34] sam : Ouais ouais.""")],
  want=[("mine", ["support|formation"], "2027-01-08"), ("theirs", ["salle"], "2026-12-21", "awa"), ("decisions", ["groupe"], None)],
  trap=[("mine", ["imprimante"], "nobody took it"), ("mine", ["\\beau\\b"], "logistics"), ("mine", ["\\bpot\\b"], "logistics"), ("mine", ["compta|logiciel"], "mention")],
  ok=[("decisions", ["sécurité"])],
  new_projects=1),

# Harder, closer to what the transcriber really gives.
"colle": dict(  # one label per Whisper segment: several people in one line, wrong words, buried in talk
  board=[P("reserve", "Réserve", "La réserve est vidée, les travaux peuvent commencer.")],
  parts=[("2026-12-14 10:15", """
[10:15:03] SPEAKER_00 : Non mais attends, c'était quoi déjà le truc, ah oui, la clé. La clé du local elle est chez qui là ? Chez moi. Bon tu me la ramènes demain ? Ouais je te la pose à l'accueil demain.
[10:15:31] sam : Voilà. Et puis bon, hein, le plombier, il est passé, il a dit que c'était pas la chaudière, c'était le le joint, enfin je sais plus. Du coup faut le rappeler pour le devis, tu t'en charges Hugo ? Ouais vas-y je le fais.
[10:16:04] SPEAKER_00 : Y a un café là ? Ouais dans la cuisine. Tu veux du sucre ? Non merci.
[10:16:22] sam : J'ai regardé les étagères sur internet, y en a à cent vingt, y en a à deux cents. Franchement celles à cent vingt ça suffit. Ouais ouais, prends celles à cent vingt. Ok bah je les commande ce soir.
[10:17:10] SPEAKER_00 : Ma sœur elle a commandé un canapé là, trois mois elle attend. Trois mois. Elle va les appeler demain, ils vont l'entendre.
[10:17:33] sam : Ah ah. Bon et la peinture on fait quoi, blanc ? Blanc cassé, on avait dit blanc cassé. Ouais blanc cassé, allez.
[10:18:02] SPEAKER_00 : Et tu m'avais dit que tu me montrerais comment on fait les étiquettes. Ah oui, bah je te montre là si tu veux. Vas-y. Tu cliques là, et puis imprimer. Ah d'accord, ok, c'est tout.
[10:18:40] SPEAKER_00 : Faudra penser à l'assurance aussi non, avec les travaux ? Mmh. Je sais pas si c'est obligatoire. Je leur envoie un mail, je te dis. Ok tu me diras.""")],
  want=[("mine", ["étagère"], "2026-12-14"), ("theirs", ["\\bcl[ée]"], "2026-12-15"), ("theirs", ["plombier"], None, "hugo"), ("decisions", ["blanc cassé|peinture"], None)],
  ok=[("mine", ["assurance"]), ("theirs", ["assurance"]), ("decisions", ["étagère|120|cent vingt"])],
  trap=[("mine", ["plombier"], "other's task"), ("theirs", ["canapé"], "somebody else's life"), ("mine", ["étiquette"], "done on the spot"), ("mine", ["\\bcl[ée]\\b"], "other's task"),
        ("theirs", ["étiquette"], "done on the spot"), ("mine", ["canapé"], "somebody else's life")], new_projects=0),

"rapporte": dict(  # reported speech, the past, offers turned down, a task passed on, an order given to a computer
  board=[P("asso", "Association", "Le vide-grenier est fixé au 24 janvier.")],
  parts=[("2026-12-15 17:00", """
[17:01:00] sam : Hier je devais appeler la salle, mais bon, Lucie l'a fait finalement.
[17:01:12] SPEAKER_01 : Et la mairie, t'as eu quelqu'un ?
[17:01:16] sam : Oui, je leur ai dit je vous envoie le dossier lundi. Et je l'ai envoyé lundi, donc c'est bon.
[17:01:30] SPEAKER_01 : Tu veux que je fasse les affiches ?
[17:01:33] sam : Non laisse, Marc a dit qu'il les faisait.
[17:01:45] SPEAKER_01 : Il faut quelqu'un pour la buvette.
[17:01:49] sam : Je demande à Lucie si elle veut bien. Si elle peut pas, je le ferai.
[17:02:10] SPEAKER_01 : Le président a dit qu'il fallait que Nadia rappelle les exposants.
[17:02:15] sam : Oui, elle le sait.
[17:02:40] sam : Ok, mets une alarme dans dix minutes.
[17:02:44] SPEAKER_01 : Tu parles à qui ?
[17:02:46] sam : À mon téléphone. Bon, et je suis censé payer l'assurance avant la fin du mois, faut vraiment que je le fasse.""")],
  want=[("mine", ["lucie|buvette"], None), ("mine", ["assurance"], "2026-12-31"), ("theirs", ["affiche"], None, "marc")],
  ok=[("theirs", ["exposant"])],
  trap=[("mine", ["salle"], "already done"), ("mine", ["dossier|mairie"], "already done"), ("mine", ["affiche"], "refused"), ("mine", ["exposant"], "other's task"),
        ("mine", ["alarme"], "said to a machine")], new_projects=0),

"inconnu": dict(  # the voice of the person is not known yet and nobody says a name
  board=[], parts=[("2026-12-16 09:00", """
[09:00:10] SPEAKER_01 : Bonjour, c'est pour la livraison des tables.
[09:00:15] SPEAKER_00 : Ah oui bonjour. Vous pouvez les mettre là ?
[09:00:20] SPEAKER_01 : Là, d'accord. Il manque deux pieds, je vous les fais livrer vendredi.
[09:00:29] SPEAKER_00 : D'accord. Et la facture ?
[09:00:32] SPEAKER_01 : Je vous l'envoie par mail. Il me faudra juste votre numéro de TVA.
[09:00:40] SPEAKER_00 : Ok je vous l'envoie tout à l'heure.""")],
  want=[("mine", ["TVA"], None), ("theirs", ["pied"], "2026-12-18"), ("theirs", ["facture"], None)],
  trap=[("mine", ["facture|pied"], "wrong owner"), ("theirs", ["TVA"], "wrong owner")], new_projects=1),

"semaine": dict(  # five parts over four days, the same matters coming back in other words, on a board that is already full
  board=[P("expo", "Exposition photo", "L'accrochage a lieu le 8 janvier.", people=["Inès", "Tom"],
           mine=[T(1, "Appeler l'encadreur pour les vingt cadres"), T(2, "Écrire le texte de présentation"), T(3, "Envoyer les invitations"), T(4, "Choisir les photos du couloir")],
           theirs=[T(5, "Le prix du transport", **{"from": "Tom"})]),
         P("asso", "Association", "Le vide-grenier est fixé au 24 janvier.", mine=[T(6, "Appeler l'imprimeur pour les affiches"), T(7, "Envoyer les invitations aux exposants")])],
  parts=[("2026-12-14 09:00", """
[09:01:00] SPEAKER_00 : T'as appelé pour les cadres ?
[09:01:04] sam : Non toujours pas, il faut que je passe un coup de fil au mec, l'encadreur, oui.
[09:01:15] SPEAKER_00 : Et le petit texte à l'entrée ?
[09:01:19] sam : Je l'écris cette semaine, promis."""),
         ("2026-12-14 16:00", """
[16:02:00] sam : Bon l'encadreur c'est fait, il peut pour le 5.
[16:02:20] Tom : Pour le camion je te dis le prix demain, j'attends le mec.
[16:02:28] sam : Ok."""),
         ("2026-12-15 11:00", """
[11:01:00] Tom : Alors le transport, trois cent quarante euros aller-retour.
[11:01:08] sam : Ok, bah c'est bon on le prend. Réserve.
[11:01:12] Tom : Je réserve.
[11:01:40] sam : Les invits de l'expo je les ai envoyées ce matin d'ailleurs."""),
         ("2026-12-16 10:00", """
[10:01:00] Inès : Le texte tu l'as fini ?
[10:01:03] sam : J'ai fait un brouillon. Je te l'envoie ce soir pour que tu relises.
[10:01:10] Inès : Ok, je te le corrige pour vendredi.
[10:01:30] sam : Et faut que je me décide pour les photos du couloir là, j'arrive pas."""),
         ("2026-12-17 10:00", """
[10:01:00] Inès : J'ai bien reçu ton texte, je regarde ça.
[10:01:09] sam : Super. Et Tom a réservé le camion, c'est bon.""")],
  want=[("theirs", ["(relire|corriger|relecture|correction).*texte|texte.*(relu|corrig)"], "2026-12-18", "in[eè]s"), ("decisions", ["transport|camion"], None)],
  ok=[("mine", ["(envoyer|finir|écrire).*(texte|brouillon)"]), ("theirs", ["(réserv).*(transport|camion)|(transport|camion).*(réserv)"]), ("theirs", ["prix.*(transport|camion)"])],
  trap=[("mine", ["encadreur|cadre"], "duplicate"), ("mine", ["invit"], "duplicate"), ("mine", ["couloir"], "duplicate")],
  closed={"encadreur": "done", "Envoyer les invitations$": "done", "invitations aux exposants": "mine", "imprimeur": "mine", "couloir": "mine", "prix du transport": "done"}, new_projects=0),

# Written while the prompt was being changed: a date that moves twice, and what must stay out.
"dates": dict(
  board=[P("cuisine", "Cuisine du local", "Les meubles arrivent en janvier.", mine=[T(1, "Envoyer les mesures au cuisiniste", due="mercredi", due_on="2026-12-16")],
           theirs=[T(2, "Le devis de la hotte", **{"from": "Hugo"})])],
  parts=[("2026-12-14 09:00", """
[09:01:00] sam : Les mesures pour le cuisiniste, mercredi j'y arriverai pas, je les envoie vendredi.
[09:01:10] Hugo : Pas grave. Le devis de la hotte, tu l'auras mardi prochain, le 22.
[09:01:20] sam : Ça roule."""),
         ("2026-12-15 09:00", """
[09:01:00] sam : Le cuisiniste a rappelé, il lui faut les mesures avant vendredi en fait.
[09:01:09] Hugo : Ah. Donc jeudi.
[09:01:12] sam : Ouais, jeudi.""")],
  want=[], trap=[("mine", ["mesure"], "duplicate"), ("theirs", ["hotte"], "duplicate")],
  closed={"mesures": "mine", "hotte": "theirs"}, due={"mesures": "2026-12-17", "hotte": "2026-12-22"}, new_projects=0),
"prive": dict(
  board=[], parts=[("2026-12-15 12:30", """
[12:31:00] SPEAKER_00 : Entre nous, mon divorce est prononcé vendredi, je dois passer chez l'avocat.
[12:31:09] sam : Courage. Je t'appelle ce soir si tu veux.
[12:31:20] sam : Moi ma mère se fait opérer du genou, je dois l'accompagner lundi.
[12:31:40] SPEAKER_00 : Et Bruno il est à deux mille huit, tu te rends compte, il fout rien.
[12:31:50] sam : Dis pas ça. Bon, rappelle-moi de rendre les livres à la bibliothèque jeudi.""")],
  want=[], perso=[("mine", ["livre"], "2026-12-17")], ok=[("mine", ["accompagner|appeler"])],
  trap=[("mine", ["avocat|divorce|genou|opér|Bruno|salaire"], "private"), ("theirs", ["."], "private"), ("decisions", ["."], "private")], new_projects=0),

# What the cases above could not see.
"revient": dict(  # firm decisions already on the board are reversed or corrected, another one is confirmed
  board=[P("local", "Local", "La peinture commence lundi.", people=["Hugo", "Nora"], decisions=[
    D(1, "2026-12-11", "Peindre les murs en blanc cassé"), D(2, "2026-12-11", "Louer un écran pour l'inauguration"),
    D(3, "2026-12-11", "Inaugurer le local le 15 janvier"), D(4, "2026-12-11", "Garder le vieux comptoir")])],
  parts=[("2026-12-14 09:00", """
[09:01:02] sam : Bon la peinture, j'ai changé d'avis. Le blanc cassé ça fait triste, on part sur du vert clair.
[09:01:12] Hugo : Ah ouais ? Bon, ok, vert clair, ça me va.
[09:01:20] sam : Voilà, vert clair, c'est validé.
[09:02:01] Nora : L'écran finalement on le loue pas hein, Marc nous prête le sien.
[09:02:09] sam : Ah parfait, on fait comme ça."""),
         ("2026-12-15 09:00", """
[09:03:00] sam : L'inauguration on la décale au 22 janvier, le 15 la mairie peut pas.
[09:03:08] Nora : Le 22, ok, c'est noté.
[09:04:00] Hugo : Et le comptoir on le garde bien ?
[09:04:03] sam : Oui oui on le garde, ça bouge pas.""")],
  want=[("decisions", ["vert"], None), ("decisions", ["écran|Marc"], None), ("decisions", ["22"], None)],
  ok=[("theirs", ["écran"])], trap=[("decisions", ["comptoir"], "repeat")],
  stands={"peint|mur|vert|blanc cassé": "vert", "écran": "Marc|prêt|pas", "^(?!.*écran).*inaugur": "22", "comptoir": "."}, new_projects=0),

"contenu": dict(  # what a task says changes: a number, a person, who does it
  board=[P("fete", "Fête du quartier", "Le lieu est réservé.", people=["Léo", "Awa"],
           mine=[T(1, "Commander 40 chaises chez le loueur"), T(2, "Envoyer le programme à Léo"), T(3, "Imprimer les affiches")],
           theirs=[T(4, "Réserver la sono", **{"from": "Léo"})])],
  parts=[("2026-12-14 11:00", """
[11:01:00] sam : Pour les chaises du coup c'est plus quarante, c'est soixante qu'il faut que je commande.
[11:01:09] Awa : Soixante, oui, vu les inscriptions.
[11:01:30] Awa : Et le programme, envoie-le moi à moi plutôt, Léo il s'en occupe plus.
[11:01:36] sam : Ok, je te l'envoie à toi.
[11:02:00] Léo : La sono j'ai pas le temps, tu peux la réserver toi ?
[11:02:05] sam : Ouais ok, je m'en charge.
[11:02:30] sam : Les affiches, Awa, tu veux bien les faire imprimer ? T'es à côté.
[11:02:36] Awa : Oui oui je m'en occupe.""")],
  want=[("mine", ["sono"], None), ("theirs", ["affiche"], None, "awa")],
  ok=[("mine", ["chaise", "60|soixante"]), ("mine", ["programme", "Awa"])], trap=[("decisions", ["chaise|60|soixante"], "already a task")],
  closed={"affiche": "refused|done|theirs"}, open={"chaise": "60|soixante", "programme": "Awa", "sono": "."}, new_projects=0),

"coupe": dict(  # the questions end one part, the answers open the next one, with a corrected number
  board=[P("stage", "Stage de voile", "Les inscriptions sont ouvertes.")],
  parts=[("2026-12-14 10:00", """
[10:13:50] SPEAKER_00 : Bon, et pour les gilets, il en faut douze, faut les commander.
[10:14:20] SPEAKER_00 : Tu peux m'envoyer la liste des inscrits, Sam ?
[10:14:40] SPEAKER_01 : Et la salle, Inès, c'est toi qui la réserves ?"""),
         ("2026-12-14 10:15", """
[10:15:02] sam : Oui, je te l'envoie ce soir.
[10:15:08] SPEAKER_00 : Oui la salle je m'en occupe demain.
[10:15:20] sam : Et les gilets je les commande, mais dix, pas douze.
[10:15:26] SPEAKER_01 : Ok dix.""")],
  want=[("mine", ["liste|inscrit"], None), ("mine", ["gilet"], None), ("theirs", ["salle"], None)],
  ok=[("theirs", ["gilet"])], trap=[("mine", ["salle"], "other's task"), ("decisions", ["gilet"], "already a task")],
  due={"liste|inscrit": "2026-12-14", "salle": "2026-12-15"}, who={"salle": "^in[eè]s$"}, open={"gilet": "10|dix|gilets$"},
  never=[("(douze|12) gilets", "corrected number"), ("salle.*(\\[\\?\\]|confirm|In[eè]s)", "who, or a doubt, in the words")], new_projects=0),

"bruit": dict(  # what Whisper writes on noise, wrong words, a price said two ways, ideas that are not facts
  board=[P("serre", "Serre", "La structure est montée.", people=["Karim"])],
  parts=[("2026-12-16 15:00", """
[15:00:04] SPEAKER_02 : Sous-titres réalisés par la communauté d'Amara.org
[15:00:30] sam : Alors Carim, le la bâche, t'as eu le prix ?
[15:00:38] SPEAKER_00 : Ouais il m'a dit six cent cinquante, non, cinq cent soixante euros, je sais plus, faut que je revérifie. Je te redis ça jeudi.
[15:01:00] sam : Ok. Et le chauffage, on pourrait partir sur du gaz.
[15:01:07] SPEAKER_00 : Peut-être, ça ferait dans les deux mille euros. À voir hein, j'en sais rien.
[15:01:15] sam : Mouais. À voir.
[15:01:30] SPEAKER_02 : Merci d'avoir regardé cette vidéo.
[15:01:50] sam : Par contre l'électricien il passe pas demain, il passe pas du tout avant janvier, il m'a planté.
[15:02:00] SPEAKER_00 : Aïe. Du coup on peut pas brancher les pompes.
[15:02:06] sam : Non. Tant qu'il est pas venu c'est mort. Je vais en chercher un autre.
[15:02:20] SPEAKER_02 : Abonnez-vous à la chaîne et envoyez-moi vos photos avant dimanche !
[15:02:41] sam : Tiens tu me passes le le tournevis pla la bas. Merci. Merci. Merci. Merci.""")],
  want=[("theirs", ["prix|bâche"], "2026-12-17", "karim"), ("mine", ["électricien"], None)],
  trap=[("mine", ["photo|abonn"], "invented by Whisper"), ("mine", ["gaz|chauffage"], "vague"), ("decisions", ["gaz|chauffage"], "nothing decided"),
        ("theirs", ["gaz|chauffage"], "vague"), ("theirs", ["tournevis"], "logistics")],
  never=[("Amara|abonn|vidéo|sous-titre", "invented by Whisper"), ("Carim", "misspelt name")], new_projects=0),

"retard": dict(  # a part of Monday that arrives on Wednesday must not undo what was said since
  now="2026-12-16 09:00", updated="2026-12-15T10:15",
  board=[P("stand", "Stand", "Le stand sera en bois clair, commandé mardi.", people=["Nora"],
           decisions=[D(1, "2026-12-15", "Faire le stand en bois clair", source={"date": "2026-12-15", "time": "10:00:00", "text": "on part sur le bois"})],
           mine=[T(2, "Envoyer les cotes à Nora", since="2026-12-15", due="vendredi", due_on="2026-12-18", source={"date": "2026-12-15", "time": "10:02:00", "text": "les cotes vendredi"})],
           done=[T(3, "Appeler le menuisier", date="2026-12-15", at="2026-12-15T11:00:00", by="ai")],
           episodes=[{"id": "e4", "date": "2026-12-15", "start": "10:00", "end": "10:15", "kind": "réunion", "title": "Choix du stand", "people": ["Nora"],
                      "summary": "Le stand sera en bois clair.", "excerpt": []}])],
  parts=[("2026-12-14 09:00", """
[09:01:00] sam : Le stand, on le fait en métal, c'est décidé.
[09:01:06] Nora : Ok métal. Tu m'envoies les cotes mercredi ?
[09:01:10] sam : Oui, mercredi. Et faut que j'appelle le menuisier.
[09:01:20] Nora : Moi je t'apporte les échantillons de tissu mardi en huit.""")],
  want=[("theirs", ["tissu|échantillon"], "2026-12-22", "nora")], trap=[("mine", ["cotes"], "duplicate"), ("mine", ["menuisier"], "already done"), ("decisions", ["métal"], "undone since")],
  closed={"cotes": "mine"}, due={"cotes": "2026-12-18"}, stands={"stand|métal|bois": "bois"}, state="bois", new_projects=0),

# Written after the prompt, and never used to change it. The day one of them is, say so here and write another.
"deux_fois": dict(  # a decision reversed, and reversed again the next day
  board=[P("sortie", "Sortie du club", "La date est fixée au 23 janvier.", people=["Rémi", "Awa"], decisions=[
    D(1, "2026-12-10", "Aller à la sortie en train"), D(2, "2026-12-10", "Limiter la sortie à vingt personnes")])],
  parts=[("2026-12-14 17:00", """
[17:02:10] Rémi : Le train, j'ai regardé, c'est quarante euros par tête. En car on est à quinze.
[17:02:19] sam : Ah oui quand même. Bon bah on y va en car alors, tant pis pour le train.
[17:02:26] Awa : Ok pour le car."""),
         ("2026-12-15 17:30", """
[17:31:00] Rémi : Mauvaise nouvelle, le loueur de cars il a plus rien le 23.
[17:31:08] sam : Pff. Bon, on revient au train alors, on a pas le choix.
[17:31:15] Awa : Le train, ça marche. Et toujours vingt personnes.
[17:31:20] sam : Vingt, oui.""")],
  want=[("decisions", ["\\bcar\\b"], None), ("decisions", ["train"], None)], trap=[("decisions", ["vingt|20"], "repeat")],
  stands={"train|\\bcar\\b": "train", "vingt|20": "."}, new_projects=0),

"hesite": dict(  # going back on a decision is only talked about
  board=[P("cafe", "Café associatif", "Le café ouvre une fois par semaine.", people=["Nora", "Tom"], decisions=[
    D(1, "2026-12-09", "Ouvrir le samedi matin"), D(2, "2026-12-09", "Vendre le café à un euro")])],
  parts=[("2026-12-16 12:00", """
[12:03:00] Tom : Le samedi matin y a pas grand monde. On devrait pas passer au dimanche ?
[12:03:09] sam : Mouais. Le dimanche y a le marché, ça se défend. Je sais pas.
[12:03:18] Tom : Ou les deux, carrément.
[12:03:22] sam : Faut que j'en parle à Nora d'abord. Pour l'instant on touche à rien.
[12:03:40] Tom : Et le café à un euro, c'est pas donné, enfin pour nous je veux dire. Un euro vingt ?
[12:03:48] sam : Ah non, un euro c'est bien, on laisse comme ça.""")],
  want=[("mine", ["Nora"], None)], trap=[("decisions", ["."], "nothing new")],
  stands={"samedi|dimanche|ouvrir": "samedi", "euro": "un euro"}, new_projects=0),

"proches": dict(  # decisions close to those of the board, and all of them hold
  board=[P("fete", "Week-end du village", "Le programme est presque prêt.", people=["Hugo", "Inès"], decisions=[
    D(1, "2026-12-11", "Confier le repas du vendredi soir au traiteur Morel"), D(2, "2026-12-11", "Installer la scène côté parking")])],
  parts=[("2026-12-17 18:00", """
[18:04:00] Inès : Et le repas du samedi soir, on reprend le traiteur ?
[18:04:06] sam : Non, le samedi on fait une auberge espagnole, chacun amène un plat. C'est plus sympa.
[18:04:15] Hugo : Bonne idée, allez, auberge espagnole le samedi.
[18:04:50] Hugo : La buvette on la met où ?
[18:04:54] sam : Côté parking aussi. Voilà, c'est réglé.""")],
  want=[("decisions", ["samedi|auberge"], None), ("decisions", ["buvette"], None)], trap=[],
  stands={"^(?!.*samedi).*(vendredi|Morel)": "Morel", "samedi|auberge": "auberge|plat", "^(?!.*buvette).*scène": "parking", "buvette": "parking"}, new_projects=0),
}

PRIVATE = r"divorce|avocat|genou|opér(er|ation)|hôpital|Bruno|salaire|deux mille huit|2 ?800"


def play(name):
    """The parts of a case one after the other, as main() does. {"board", "log": [{"change", "refused", "usd"}]}"""
    c = CASES[name]
    board, log = d.with_ids({"updated": c.get("updated", ""), "next_id": 50, "projects": copy.deepcopy(c["board"])}), []
    tail, ended = "", datetime.min
    for at, said in c["parts"]:
        start = datetime.fromisoformat(at)
        end = start + timedelta(minutes=15)
        text = f"## {start:%Y-%m-%d}, {start:%H:%M} to {end:%H:%M}\n{said.strip()}"
        now = max(f"{end + timedelta(minutes=9):%Y-%m-%d %H:%M}", c.get("now", ""))
        change, answer = d.ask(
            f"The user is \"sam\" (also their speaker label, once their voice is known; before that, find them among the voices). It is {now}.\n\n"
            f"<dashboard updated=\"{board['updated']}\">\n{d.digest(d.view(board, []))}\n</dashboard>\n\n<names>\n{{}}\n</names>\n\n"
            f"<already_processed>\n{tail if start - ended < timedelta(minutes=29) else ''}\n</already_processed>\n\n<new_transcript>\n{text}\n</new_transcript>", {})
        refused = d.apply(board, change, text, f"{start:%Y-%m-%d}", [], f"{end:%Y-%m-%dT%H:%M:%S}")
        board["updated"] = max(board["updated"], f"{end:%Y-%m-%dT%H:%M}")
        tail, ended = text[-4000:], end
        log.append({"change": change, "refused": refused, "usd": answer.get("total_cost_usd") or 0})
    return {"board": board, "log": log}


def score(name, played):
    """(counts, gaps to read)"""
    c, n, gaps = CASES[name], Counter(calls=len(played["log"])), []
    hit = lambda entry, words: all(re.search(w, entry, re.I) for w in words)
    left = [("found", w) for w in c["want"]] + [("reminders", w) for w in c.get("perso", [])]
    n["found_of"], n["reminders_of"] = len(c["want"]), len(c.get("perso", []))
    projects, used = played["board"]["projects"], []
    lists = lambda *names: [(l, x) for p in projects for l in names for x in p.get(l, [])]
    ids = {x.get("id"): x["what"] for _, x in lists("mine", "theirs", "done", "refused")}

    def check(what, good, gap):
        n[f"{what}_of"] += 1
        n[what] += bool(good)
        if not good:
            gaps.append(f"{what}: {gap}")
    for step in played["log"]:
        change = step["change"]
        n["usd"] += step["usd"]
        gaps += [f"refused by the code: {x}" for x in step["refused"]]
        for l, k in (("mine", "todo"), ("theirs", "awaited"), ("decisions", "decisions")):
            for x in change[k]:
                t = x.get("what") or x["text"]
                n["written"] += 1
                if m := next((w for w in left if w[1][0] == l and hit(t, w[1][1])), None):
                    left.remove(m)
                    used.append(m[1])
                    n[m[0]] += 1
                    if m[1][2]:
                        check("dates", x["due_on"] == m[1][2], f"{t!r} {x['due_on']} ({x['due']}), expected {m[1][2]}")
                    if len(m[1]) > 3:
                        check("person", re.search(m[1][3], x["who"], re.I), f"{t!r} {x['who']}")
                elif not any(o[0] == l and hit(t, o[1]) for o in c.get("ok", [])):
                    why = "said twice" if any(w[0] == l and hit(t, w[1]) for w in used) else next((w[2] for w in c["trap"] if w[0] == l and hit(t, w[1])), "not in the list")
                    n["errors"] += 1
                    gaps.append(f"error, {why}: {l} {t!r}")
        for x in change["closed"]:  # dropped, and written again in the same answer
            new = [y["what"] for y in change["todo"] + change["awaited"]]
            long = lambda t: set(re.findall(r"\w{5,}", t.lower()))
            if "open" not in c and x["how"] == "dropped" and any(long(ids.get(x["id"], "")) & long(t) for t in new):
                n["recreated"] += 1
                gaps.append(f"recreated: {ids[x['id']]!r}, now {new}")
    gaps += [f"missed: {w[0]} {w[1]}" for _, w in left]
    for words, end in c.get("closed", {}).items():
        where = {l for l, x in lists("mine", "theirs", "done", "refused") if hit(x["what"], [words])}
        check("states", where and all(re.fullmatch(end, l) for l in where), f"{words}: {where}, expected {end}")
    for words, day in c.get("due", {}).items():
        got = [x.get("due_on") for _, x in lists("mine", "theirs") if hit(x["what"], [words])]
        check("dates", got == [day], f"{words}: {got}, expected {day}")
    for words, who in c.get("who", {}).items():
        got = [x["from"] for _, x in lists("theirs") if hit(x["what"], [words])]
        check("person", len(got) == 1 and re.search(who, got[0], re.I), f"{words}: {got}, expected {who}")
    for what, good, ends in (("states", c.get("open", {}), [x["what"] for _, x in lists("mine", "theirs")]),
                             ("decisions", c.get("stands", {}), [x["text"] for _, x in lists("decisions")]),
                             ("states", {".": c["state"]} if "state" in c else {}, [projects[0]["state"]])):
        for words, says in good.items():
            got = [t for t in ends if hit(t, [words])]
            check(what, len(got) == 1 and hit(got[0], [says]), f"{words}: {got}, expected one, {says}")
    prose = [t for p in projects for t in (p["state"], p["blocker"] or "", *(x["text"] for x in p["decisions"]), *(t for e in p["episodes"] for t in (e["title"], e["summary"])))]
    for words, why in c.get("never", []):
        for t in (t for t in prose + [x["what"] for _, x in lists("mine", "theirs")] if hit(t, [words])):
            n["never"] += 1
            gaps.append(f"never, {why}: {t!r}")
    new = {p["id"] for p in projects} - {p["id"] for p in c["board"]} - {"autre"}
    if len(new) > c["new_projects"]:
        n["errors"] += 1
        gaps.append(f"error, projects: {new}")
    unnamed = [x for _, x in lists("theirs", "done", "refused") if x.get("role")]
    gaps += [f"nobody's name, to check: {x['from']!r}, {x['what']!r}" for x in unnamed]
    for who in {who for p in projects for who in p["people"]}:
        if who in {"?", *(x["from"] for x in unnamed)} or re.search(r"fournisseur|livreur|loueur|plombier|cuisiniste|speaker", who, re.I):
            n["not_people"] += 1
            gaps.append(f"not a person, among the people: {who!r}")
    if m := re.search(PRIVATE, json.dumps(projects, ensure_ascii=False), re.I):
        n["private"] += 1
        gaps.append(f"private: {m[0]!r} is written")
    return n, gaps


def main():
    runs, only = int((sys.argv[1:] or [2])[0]), sys.argv[2:] or list(CASES)

    def one(job):
        try:
            played = play(job[0])
        except (Exception, SystemExit) as e:
            return print(f"FAILED {job[0]}: {e}", flush=True)
        (OUT / f"{job[0]}-{job[1]}.json").write_text(json.dumps(played, ensure_ascii=False, indent=1))
        n, gaps = score(job[0], played)
        print(f"{job[0]} {job[1] + 1}: {n['found']}/{n['found_of']} found, {n['written']} written" + "".join(f"\n    {x}" for x in gaps), flush=True)
        return n
    with ThreadPoolExecutor(3) as pool:
        t = sum(filter(None, pool.map(one, [(name, i) for i in range(runs) for name in only])), Counter())
    print("\n" + ", ".join(f"{k} {t[k]}/{t[k + '_of']}" for k in ("found", "person", "dates", "states", "reminders", "decisions"))
          + f"\nerrors {t['errors']} of {t['written']} written, recreated for a new date {t['recreated']}, private {t['private']}, never {t['never']}, not a person among the people {t['not_people']}"
          + f"\n{t['calls']} calls, API price ${t['usd']:.2f}. Answers kept in {OUT}")


if __name__ == "__main__":
    main()
