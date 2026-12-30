import streamlit as st
from datetime import date
from urllib.request import Request, urlopen
from urllib.parse import urljoin, quote_plus, urlparse
from html.parser import HTMLParser
import re
import csv
import io
import json
import time
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError, URLError

st.set_page_config(page_title="Concours Belgique V11", page_icon="🏆")
st.title("🏆 Fou de Concours — pour les Belges")

CATEGORIES = ["Toutes", "Voyages", "Voitures", "Argent",
              "High-tech", "Alimentation", "Beauté", "Maison",
              "Culture", "Divers"]
MOIS = {"janvier": 1, "février": 2, "fevrier": 2, "mars": 3,
        "avril": 4, "mai": 5, "juin": 6, "juillet": 7,
        "août": 8, "aout": 8, "septembre": 9, "octobre": 10,
        "novembre": 11, "décembre": 12, "decembre": 12}

class AnalyseHTML(HTMLParser):
    def __init__(self):
        super().__init__()
        self.texte = []
        self.liens = []
        self.actif = None
        self.masquer = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style"):
            self.masquer += 1
        if tag == "a" and not self.masquer:
            self.actif = {"url": dict(attrs).get("href", ""), "titre": ""}

    def handle_data(self, data):
        if not self.masquer:
            self.texte.append(data)
            if self.actif is not None:
                self.actif["titre"] += data

    def handle_endtag(self, tag):
        if tag == "a" and self.actif is not None:
            self.liens.append(self.actif)
            self.actif = None
        if tag in ("script", "style"):
            self.masquer = max(0, self.masquer - 1)

def lire(url):
    req = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urlopen(req, timeout=12) as rep:
        html = rep.read(1200000).decode("utf-8", errors="replace")
    p = AnalyseHTML()
    p.feed(html)
    return p

def categorie(titre, source):
    if source == "Voyages":
        return "Voyages"
    t = titre.lower()
    mots = {
        "Voyages": ["voyage", "séjour", "week-end", "vacances", "disneyland", "hôtel"],
        "Voitures": ["voiture", "véhicule", "auto"],
        "Argent": ["carte cadeau", "bon d'achat", "cash"],
        "High-tech": ["console", "ps5", "nintendo", "iphone", "smartphone"],
        "Alimentation": ["chocolat", "pizza", "restaurant", "café"],
        "Beauté": ["parfum", "cosmétique", "maquillage"],
        "Maison": ["aspirateur", "meuble", "cuisine"],
        "Culture": ["cinéma", "concert", "livre", "spectacle"]
    }
    for cat, termes in mots.items():
        if any(m in t for m in termes):
            return cat
    return "Divers"

def trouver_date(texte):
    texte = re.sub(r"\s+", " ", texte)
    motif = (r"(?:date limite|expire le|jusqu.au|clôture|fin du concours)"
             r"\s*:?\s*(?:le\s*)?(\d{1,2})\s+"
             r"([a-zéûôè]+)\s+(20\d{2})")
    for m in re.finditer(motif, texte, re.I):
        mois = MOIS.get(m.group(2).lower())
        if mois:
            try:
                return date(int(m.group(3)), mois, int(m.group(1)))
            except ValueError:
                pass
    return None



def date_dans_titre(titre):
    """Lire une date en fin de titre : 19/11, 30l11, 08I11, 28l02/2027."""
    # Les séparateurs 'l', 'I' et '|' sont courants sur ce forum.
    motif = r"(?<!\d)(\d{1,2})\s*[/lI|]\s*(\d{1,2})(?:\s*[/lI|]\s*(20\d{2}))?(?!\d)"
    resultats = list(re.finditer(motif, titre))
    if not resultats:
        return None
    for m in reversed(resultats):
        jour, mois = int(m.group(1)), int(m.group(2))
        annee = int(m.group(3)) if m.group(3) else None
        try:
            date(annee or date.today().year, mois, jour)
        except ValueError:
            continue
        texte = f"{jour:02d}/{mois:02d}"
        if annee is not None:
            texte += f"/{annee}"
        return texte
    return None

FDC_SECTIONS = [
    ("Fou de Concours — Belgique",
     "https://www.foudeconcours.com/"),
    ("Fou de Concours — Étranger pour les Belges",
     "https://www.foudeconcours.com/"),
]


def libelle_fdc_normalise(texte):
    """Comparer les intitulés malgré les accents et espaces du nouveau forum."""
    import unicodedata
    texte = unicodedata.normalize("NFKD", str(texte or "")).casefold()
    return " ".join("".join(c for c in texte if not unicodedata.combining(c)).split())


@st.cache_data(ttl=3600, show_spinner=False)
def decouvrir_rubriques_fdc():
    """Découvrir les adresses depuis le forum lui-même, sans URL de catégorie codée en dur."""
    base = "https://www.foudeconcours.com/"
    noms = {
        "Fou de Concours — Belgique": "concours belges pour les belges",
        "Fou de Concours — Étranger pour les Belges": "concours etrangers pour les belges",
        "Fou de Concours — Journaliers": "concours journaliers",
        "Fou de Concours — Mensuels": "concours mensuels",
    }
    rubriques = {}
    pages = [base, base + "forums/concours-reguliers.26/"]
    for adresse in pages:
        try:
            page = lire(adresse)
        except Exception:
            continue
        for lien_info in page.liens:
            texte = libelle_fdc_normalise(lien_info.get("titre"))
            destination = urljoin(adresse, lien_info.get("url") or "")
            parsed = urlparse(destination)
            if (parsed.hostname or "").removeprefix("www.") != "foudeconcours.com":
                continue
            if "/forums/" not in parsed.path and "/forum/" not in parsed.path:
                continue
            if "/threads/" in parsed.path:
                continue
            for source, nom in noms.items():
                if texte == nom or texte.startswith(nom + " "):
                    rubriques.setdefault(source, destination.split("?")[0].split("#")[0])
    # La nouvelle structure du forum comporte parfois les sous-rubriques sur
    # la page 'Concours réguliers' uniquement.
    return rubriques


@st.cache_data(ttl=3600)
def sources_regulieres():
    rubriques = decouvrir_rubriques_fdc()
    noms = ("Fou de Concours — Journaliers", "Fou de Concours — Mensuels")
    return [(nom, rubriques[nom]) for nom in noms if nom in rubriques], [
        nom for nom in noms if nom not in rubriques
    ]


def url_sujet_fdc(lien):
    """Accepte les anciens liens du forum et les nouvelles discussions XenForo."""
    analyse = urlparse(lien)
    if (analyse.hostname or "").removeprefix("www.") != "foudeconcours.com":
        return None
    chemin = analyse.path.rstrip("/")
    # Nouveau forum : /threads/titre-du-concours.12345/
    nouveau = re.match(r"^/threads/[^/]+\.\d+$", chemin, re.I)
    # Ancien forum : /forum/concours/rubrique/1728415-titre
    ancien = re.match(r"^/forum/concours/.+/\d{5,}-[^/]+$", chemin, re.I)
    if not nouveau and not ancien:
        return None
    return "https://www.foudeconcours.com" + chemin + "/"


# Liens directs confirmés par l'utilisatrice, associés à leur édition précise.
LIENS_DIRECTS_VERIFIES = [
    {
        "mots": ("festival", "cin", "moustique", "17l11"),
        "lien": "https://www.moustique.be/concours/2026/11/09/concours-remportez-vos-places-pour-la-26eme-edition-du-cinemamed-clone-PEIKUIGDJFHTRKYXPMFKNBBD6Q/",
        "fin": date(2026, 11, 17),
    },
]

def lien_direct_confirme(concours):
    titre = concours["titre"].casefold()
    for entree in LIENS_DIRECTS_VERIFIES:
        if all(mot in titre for mot in entree["mots"]):
            return entree
    return None


def liens_sans_erreur(url):
    try:
        return liens_externes_du_sujet(url)
    except Exception:
        return []


@st.cache_data(ttl=3600)
def liens_externes_du_sujet(url):
    """Propose les liens externes trouvés sur le sujet, jamais un lien inventé."""
    page = lire(url)
    candidats = []
    domaines_refuses = (
        "foudeconcours.com", "google.com", "google.be", "facebook.com",
        "instagram.com", "x.com", "twitter.com", "youtube.com",
        "youtu.be", "tiktok.com", "pinterest.com",
    )
    mots_ignores = ("connexion", "inscription au forum", "se connecter",
                    "règlement du forum", "signaler", "profil", "partager")
    for lien_info in page.liens:
        destination = urljoin(url, lien_info["url"])
        analyse = urlparse(destination)
        domaine = (analyse.hostname or "").lower()
        if analyse.scheme not in ("https", "http") or not domaine:
            continue
        if domaine.startswith("www."):
            domaine = domaine[4:]
        if any(domaine == bloque or domaine.endswith("." + bloque) for bloque in domaines_refuses):
            continue
        if destination.lower().split("?")[0].endswith(
            (".jpg", ".jpeg", ".png", ".gif", ".webp", ".pdf", ".svg")
        ):
            continue
        libelle = " ".join(lien_info["titre"].split())
        if any(mot in libelle.casefold() for mot in mots_ignores):
            continue
        if destination not in candidats:
            candidats.append(destination)
    return candidats[:6]


def date_limite_du_titre(titre):
    """Lit les dates du titre sans inventer l'année lorsqu'elle est absente."""
    texte = date_dans_titre(titre)
    if not texte:
        return None
    parties = [int(x) for x in texte.split("/")]
    jour, mois = parties[:2]
    aujourd_hui = date.today()
    if len(parties) == 3:
        annee = parties[2]
    else:
        annee = aujourd_hui.year
        # Un concours annoncé en fin d'année peut terminer en janvier/février.
        if aujourd_hui.month >= 10 and mois <= 3:
            annee += 1
    try:
        return date(annee, mois, jour)
    except ValueError:
        return None


@st.cache_data(ttl=1800)
def chercher_foudeconcours():
    resultats, erreurs = [], []
    vus = set()
    rubriques = decouvrir_rubriques_fdc()
    sources = (
        "Fou de Concours — Belgique",
        "Fou de Concours — Étranger pour les Belges",
        "Fou de Concours — Journaliers",
        "Fou de Concours — Mensuels",
    )
    for source in sources:
        adresse = rubriques.get(source)
        if not adresse:
            erreurs.append(source)
            continue
        # Page 1 en priorité ; pages suivantes si présentes.
        pages = [adresse]
        if source in sources[:2]:
            base = adresse.rstrip("/")
            # XenForo utilise /page-2, l'ancien forum /page2.
            if "/forums/" in urlparse(adresse).path:
                pages.extend((base + "/page-2", base + "/page-3"))
            else:
                pages.extend((base + "/page2", base + "/page3"))
        source_lue = False
        nombre_avant = len(resultats)
        for numero, url in enumerate(pages):
            try:
                page = lire(url)
                source_lue = True
                for element in page.liens:
                    titre = " ".join((element.get("titre") or "").split())
                    if not 12 <= len(titre) <= 190:
                        continue
                    lien = url_sujet_fdc(urljoin(url, element.get("url") or ""))
                    if not lien or lien in vus:
                        continue
                    # Écarter les concours Facebook, Instagram et autres réseaux.
                    texte_reseau = (titre + " " + lien).casefold()
                    if re.search(r"facebook|face-book|(^|\W)fb(\W|$)|instagram|(^|\W)ig(\W|$)|tiktok", texte_reseau):
                        continue
                    if re.search(r"^(important|reglement|règlement|concours expires|concours expirés)", titre, re.I):
                        continue
                    vus.add(lien)
                    resultats.append({
                        "titre": titre,
                        "url": lien,
                        "categorie": categorie(titre, ""),
                        "source": source,
                        "date_non_confirmee": True,
                        "date_titre": date_dans_titre(titre),
                        "limite_calculee": date_limite_du_titre(titre),
                    })
            except Exception:
                if numero == 0:
                    erreurs.append(source)
        # Une page peut répondre avec une page d'accueil ou un blocage
        # anti-robot : ne pas considérer cela comme une collecte réussie.
        if (not source_lue or len(resultats) == nombre_avant) and source not in erreurs:
            erreurs.append(source)
    return resultats[:180], erreurs

# Sources supplémentaires : pages officielles avec des formulaires sur leur site.
# Ne jamais deviner une adresse de concours ni importer des liens sociaux.
SOURCES_BELGES_DIRECTES = [
    ("Radio Contact", "https://www.radiocontact.be/concours/"),
    ("Nostalgie", "https://www.nostalgie.be/concours"),
    ("FUN Radio", "https://www.funradio.be/concours/"),
    ("NRJ Belgique", "https://www.nrj.be/concours"),
    ("RTLplay", "https://concours.rtlplay.be/"),



def concours_sur_reseau_social(titre, adresse):
    texte = (titre + " " + adresse).casefold()
    return bool(re.search(r"facebook|face-book|instagram|insta\b|tiktok", texte))


def nouveau_concours_direct(titre, lien, source):
    return {
        "titre": titre,
        "url": lien,
        "categorie": categorie(titre, ""),
        "source": source,
        "date_non_confirmee": True,
        "date_titre": None,
        "limite_calculee": None,
        "lien_direct_officiel": True,
    }


@st.cache_data(ttl=1800)
def chercher_sources_belges():
    """Lire les listes de concours des organisateurs sans scraper les réseaux sociaux."""
    trouves, erreurs = [], []
    vus = set()
    for source, adresse in SOURCES_BELGES_DIRECTES:
        try:
            page = lire(adresse)
            for element in page.liens:
                lien = urljoin(adresse, element["url"])
                analyse = urlparse(lien)
                domaine = (analyse.hostname or "").lower()
                chemin = analyse.path.rstrip("/")
                domaine_attendu = {
                    "Radio Contact": "radiocontact.be",
                    "Nostalgie": "nostalgie.be",
                    "FUN Radio": "funradio.be",
                    "NRJ Belgique": "nrj.be",
                    "RTLplay": "concours.rtlplay.be",
                }[source]
                domaine_ok = domaine.removeprefix("www.") == domaine_attendu
                if source == "Radio Contact":
                    valide = (
                        domaine_ok and chemin.startswith("/concours/")
                        and chemin not in ("/concours/past", "/concours/actifs")
                    )
                elif source in ("Nostalgie", "NRJ Belgique"):
                    # Uniquement les fiches numérotées : pas les menus ou index.
                    valide = domaine_ok and bool(re.match(r"^/concours/\d+(/|$)", chemin))
                elif source == "RTLplay":
                    # Pages de participation HTML individuelles sur le site RTLplay.
                    valide = domaine_ok and bool(re.match(r"^/[a-z0-9][a-z0-9-]*\.html$", chemin, re.I))
                else:
                    # Liens de fiches de concours, hors page d'index.
                    valide = domaine_ok and chemin.startswith("/concours/") and chemin != "/concours"
                if source in ("Nostalgie", "FUN Radio", "NRJ Belgique", "RTLplay") and (
                    lien.rstrip("/") == adresse.rstrip("/")
                ):
                    valide = False
                if not valide or lien in vus:
                    continue
                titre = " ".join(element["titre"].split())
                if len(titre) < 12:
                    # Le lien de l'image peut ne contenir aucun texte.
                    titre = chemin.rsplit("/", 1)[-1].replace("-", " ").capitalize()
                if not 12 <= len(titre) <= 190:
                    continue
                if concours_sur_reseau_social(titre, lien):
                    continue
                vus.add(lien)
                trouves.append(nouveau_concours_direct(titre, lien, source))
        except Exception:
            erreurs.append(source)
    return trouves[:100], erreurs


# Concours ponctuels confirmés sur les pages officielles, avec dates de fin.
# Ne pas conserver une URL ponctuelle au-delà de son édition.
CONCOURS_DIRECTS_VERIFIES = [
    {
        "titre": "Matelec — Concours de fin d'année (PS5, GTA 6 et lanterne)",
        "url": "https://www.matelec.be/jeu-concours/concours-ps5-gta6-matelec/",
        "source": "Matelec",
        "fin": date(2027, 1, 1),
    },
    {
        "titre": "Info-Lux — Concours de Noël : cadeaux cachés",
        "url": "https://www.info-lux.com/concours-noel-info-lux/",
        "source": "Info-Lux",
        "fin": date(2027, 1, 3),
    },
    {
        "titre": "CarCentrale — Gagnez 2 entrées pour le Salon de l'Auto 2027",
        "url": "https://carcentrale.be/fr/concours-salon-auto",
        "source": "CarCentrale",
        "fin": date(2027, 1, 3),
    },
    {
        "titre": "Flaronis — Gagnez un appareil DOMO (participation gratuite possible par e-mail)",
        "url": "https://flaronis.com/en/pages/concours-domo",
        "source": "Flaronis",
        "fin": date(2027, 1, 28),
    },
]


def concours_officiels_ponctuels():
    """Pages vérifiées ; le nettoyage des concours passés est automatique."""
    aujourdhui = date.today()
    resultats = []
    for entree in CONCOURS_DIRECTS_VERIFIES:
        if entree["fin"] < aujourdhui:
            continue
        concours = nouveau_concours_direct(
            entree["titre"], entree["url"], entree["source"]
        )
        concours["limite_calculee"] = entree["fin"]
        concours["date_non_confirmee"] = False
        resultats.append(concours)
    return resultats


def chercher(inclure_forum=True):
    """Privilégier les liens officiels ; le forum reste facultatif."""
    resultats, erreurs = chercher_sources_belges()
    resultats = list(resultats)
    liens_officiels = {x["url"].rstrip("/") for x in resultats}
    for concours in concours_officiels_ponctuels():
        if concours["url"].rstrip("/") not in liens_officiels:
            resultats.append(concours)
    if inclure_forum:
        forum, erreurs_forum = chercher_foudeconcours()
        erreurs += erreurs_forum
        liens_vus = {x["url"].rstrip("/") for x in resultats}
        for concours in forum:
            if concours["url"].rstrip("/") not in liens_vus:
                resultats.append(concours)
                liens_vus.add(concours["url"].rstrip("/"))
    return resultats, erreurs

@st.cache_data(ttl=3600)
def date_concours(url):
    try:
        return trouver_date(" ".join(lire(url).texte))
    except Exception:
        return None

if "mes_concours" not in st.session_state:
    st.session_state.mes_concours = []
if "participations" not in st.session_state:
    st.session_state.participations = []
if "fichier_importe" not in st.session_state:
    st.session_state.fichier_importe = None

CHAMPS_CARNET = [
    "concours", "url", "source", "date_participation",
    "nombre_envoye", "question_subsidiaire", "notes"
]

def exporter_carnet(lignes):
    tampon = io.StringIO()
    ecrivain = csv.DictWriter(tampon, fieldnames=CHAMPS_CARNET, extrasaction="ignore")
    ecrivain.writeheader()
    ecrivain.writerows(lignes)
    return tampon.getvalue().encode("utf-8-sig")



# Connexion personnelle à Supabase ; les identifiants restent uniquement dans la session.
def configuration_supabase():
    try:
        base = str(st.secrets["SUPABASE_URL"]).rstrip("/")
        cle = str(st.secrets["SUPABASE_PUBLISHABLE_KEY"])
        return base, cle
    except (KeyError, FileNotFoundError):
        return None, None

def requete_supabase(chemin, methode="GET", donnees=None, avec_session=True):
    base, cle = configuration_supabase()
    if not base or not cle:
        raise RuntimeError("Connexion Supabase non configurée dans les Secrets Streamlit.")
    corps = json.dumps(donnees).encode("utf-8") if donnees is not None else None
    def faire_requete():
        jeton = st.session_state.get("sb_access_token") if avec_session else None
        entetes = {"apikey": cle, "Content-Type": "application/json"}
        if jeton:
            entetes["Authorization"] = "Bearer " + jeton
        if methode in ("POST", "PATCH"):
            entetes["Prefer"] = "return=representation"
        return Request(base + chemin, data=corps, headers=entetes, method=methode)
    try:
        # Les erreurs 520/502/503/504 peuvent venir d'un serveur intermédiaire.
        # Réessayer une lecture GET uniquement, jamais une écriture pour éviter
        # de dupliquer une participation ou une modification de compte.
        for tentative in range(2 if methode == "GET" else 1):
            try:
                with urlopen(faire_requete(), timeout=12) as reponse:
                    contenu = reponse.read().decode("utf-8")
                    return json.loads(contenu) if contenu else None
            except HTTPError as err:
                if err.code in (520, 502, 503, 504) and tentative == 0 and methode == "GET":
                    time.sleep(0.7)
                    continue
                raise
            except URLError:
                if tentative == 0 and methode == "GET":
                    time.sleep(0.7)
                    continue
                raise
    except HTTPError as e:
        if e.code == 401 and avec_session and st.session_state.get("sb_refresh_token"):
            renouveler_session()
            try:
                with urlopen(faire_requete(), timeout=18) as reponse:
                    contenu = reponse.read().decode("utf-8")
                    return json.loads(contenu) if contenu else None
            except HTTPError as e2:
                raise RuntimeError("Connexion expirée ou accès refusé. Reconnecte-toi.") from e2
        raise RuntimeError("Supabase a refusé la requête (code " + str(e.code) + ").") from e
    except URLError as e:
        raise RuntimeError("Impossible de joindre Supabase. Vérifie ta connexion Internet.") from e

def enregistrer_jetons(reponse):
    st.session_state.sb_access_token = reponse["access_token"]
    st.session_state.sb_refresh_token = reponse["refresh_token"]
    # Le mot de passe n'est jamais sauvegardé dans Safari.
    st.session_state.sb_browser_action = "save"

def renouveler_session():
    jeton = st.session_state.get("sb_refresh_token")
    if not jeton:
        raise RuntimeError("Reconnecte-toi.")
    resultat = requete_supabase(
        "/auth/v1/token?grant_type=refresh_token",
        "POST", {"refresh_token": jeton}, avec_session=False
    )
    enregistrer_jetons(resultat)

# Connexion conservée sur cet appareil : seul le jeton de renouvellement Supabase
# est enregistré dans le stockage local du navigateur (jamais le mot de passe).
# Ce stockage est réservé au navigateur et peut être effacé par Safari.
STOCKAGE_CONNEXION_JS = """
export default function({data, setStateValue}) {
    const cle = "concours_belgique_v11_supabase_refresh_v1";
    try {
        if (data?.action === "clear") {
            window.localStorage.removeItem(cle);
            setStateValue("refresh_token", null);
        } else if (data?.action === "save" && data?.refresh_token) {
            window.localStorage.setItem(cle, data.refresh_token);
        } else if (data?.action === "read") {
            const souvenir = window.localStorage.getItem(cle);
            if (souvenir) setStateValue("refresh_token", souvenir);
        }
    } catch (e) {
        // Safari peut bloquer le stockage local : la connexion manuelle reste possible.
    }
}
"""

def restaurer_connexion_navigateur():
    """Retrouve une session Supabase sur le même navigateur, sans mot de passe."""
    try:
        composant = st.components.v2.component(
            "concours_belgique_memoire_connexion", js=STOCKAGE_CONNEXION_JS
        )
    except AttributeError:
        st.caption("La mémorisation nécessite une version récente de Streamlit.")
        return

    action = st.session_state.get("sb_browser_action", "read")
    jeton = (st.session_state.get("sb_refresh_token", "") if action == "save" else "")
    # Un composant Streamlit v2 n'exécute son JavaScript qu'au montage.
    # Changer de key lors d'une sauvegarde ou déconnexion force ce montage.
    import hashlib
    empreinte = hashlib.sha256(jeton.encode("utf-8")).hexdigest()[:16] if jeton else ""
    cle_composant = "sb_memoire_navigateur_" + action + "_" + empreinte
    resultat = composant(
        key=cle_composant,
        data={"action": action, "refresh_token": jeton},
        on_refresh_token_change=lambda: None,
    )
    if (action == "read" and not st.session_state.get("sb_access_token")
            and not st.session_state.get("sb_recovery_attempted")
            and getattr(resultat, "refresh_token", None)):
        st.session_state.sb_recovery_attempted = True
        st.session_state.sb_refresh_token = resultat.refresh_token
        try:
            renouveler_session()
            st.rerun()
        except RuntimeError as erreur:
            st.session_state.pop("sb_access_token", None)
            st.session_state.pop("sb_refresh_token", None)
            if "code 400" in str(erreur) or "code 401" in str(erreur):
                st.session_state.sb_browser_action = "clear"
            else:
                st.caption("Reconnexion automatique momentanément indisponible.")

restaurer_connexion_navigateur()

def est_ancienne_adresse_fdc(url):
    """Ancienne structure de forum remplacée ; ne touche pas aux concours actuels."""
    if not isinstance(url, str):
        return False
    analyse = urlparse(url)
    return (
        (analyse.hostname or "").casefold().removeprefix("www.") == "foudeconcours.com"
        and analyse.path.casefold().startswith("/forum/concours/")
    )


def apercu_nettoyage_anciens_concours():
    """Lire les listes du profil, sans toucher au carnet des participations."""
    profil = requete_supabase("/auth/v1/user")
    metadata = (profil or {}).get("user_metadata") or {}
    cles = (
        "concours_ignores_v11",
        "concours_vus_v11",
        "concours_nouveaux_en_attente_v11",
    )
    anciennes = {}
    for cle in cles:
        valeurs = metadata.get(cle)
        if isinstance(valeurs, list):
            anciennes[cle] = [v for v in valeurs if est_ancienne_adresse_fdc(v)]
        else:
            anciennes[cle] = []
    return anciennes


def nettoyer_anciennes_adresses_fdc():
    """Enlever uniquement les URL obsolètes des listes, jamais les participations.

    Relit les données immédiatement avant modification afin de préserver les
    changements qui auraient eu lieu entre l'aperçu et le clic.
    """
    profil = requete_supabase("/auth/v1/user")
    metadata = (profil or {}).get("user_metadata") or {}
    changements = {}
    compteurs = {}
    for cle in (
        "concours_ignores_v11",
        "concours_vus_v11",
        "concours_nouveaux_en_attente_v11",
    ):
        valeurs = metadata.get(cle)
        if not isinstance(valeurs, list):
            continue
        propres = [v for v in valeurs if not est_ancienne_adresse_fdc(v)]
        if len(propres) != len(valeurs):
            changements[cle] = propres
            compteurs[cle] = len(valeurs) - len(propres)
    if changements:
        reponse = requete_supabase("/auth/v1/user", "PUT", {"data": changements})
        apres = ((reponse or {}).get("user_metadata") or {})
        for cle, valeurs in changements.items():
            if apres.get(cle) != valeurs:
                raise RuntimeError("Supabase n'a pas confirmé le nettoyage.")
    # Recharger les listes désormais plus légères depuis Supabase.
    st.session_state.pop("repere_nouveaux_v11", None)
    st.session_state.pop("concours_ignores_v11", None)
    return compteurs


def lire_concours_ignores():
    """Choix personnels enregistrés dans les métadonnées du compte Supabase."""
    if not st.session_state.get("sb_access_token"):
        return set()
    profil = requete_supabase("/auth/v1/user")
    metadonnees = (profil or {}).get("user_metadata") or {}
    liens = metadonnees.get("concours_ignores_v11") or []
    return set(x for x in liens if isinstance(x, str)) if isinstance(liens, list) else set()


def enregistrer_concours_ignores(liens):
    """Enregistre les choix dans Supabase et contrôle leur sauvegarde."""
    if not st.session_state.get("sb_access_token"):
        raise RuntimeError("Connecte-toi dans 📒 Participations pour enregistrer ce choix.")
    reponse = requete_supabase("/auth/v1/user", "PUT", {
        "data": {"concours_ignores_v11": sorted(liens)}
    })
    enregistres = ((reponse or {}).get("user_metadata") or {}).get("concours_ignores_v11")
    if enregistres is None:
        enregistres = list(lire_concours_ignores())
    if not isinstance(enregistres, list) or set(enregistres) != set(liens):
        raise RuntimeError("Supabase n'a pas confirmé l'enregistrement.")
    st.session_state.concours_ignores_v11 = set(liens)


def reperer_nouveaux_concours(liste):
    """Repère les nouveaux concours sans requêtes Supabase à chaque filtre.

    Les nouveautés non lues restent enregistrées dans le profil.
    Le repère est partagé entre les visites et les pages de recherche.
    """
    if not st.session_state.get("sb_access_token"):
        return set(), False

    liens_actuels = {
        c["url"].rstrip("/") for c in liste
        if str(c.get("url") or "").startswith("https://")
    }
    try:
        # Charger une seule fois par session, plutôt qu'à chaque clic.
        if "repere_nouveaux_v11" not in st.session_state:
            profil = requete_supabase("/auth/v1/user")
            metadata = (profil or {}).get("user_metadata") or {}
            anciens_bruts = metadata.get("concours_vus_v11")
            attente_brute = metadata.get("concours_nouveaux_en_attente_v11")
            st.session_state.repere_nouveaux_v11 = {
                "vus": set(x for x in anciens_bruts if isinstance(x, str))
                       if isinstance(anciens_bruts, list) else None,
                "attente": set(x for x in attente_brute if isinstance(x, str))
                           if isinstance(attente_brute, list) else set(),
            }

        repere = st.session_state.repere_nouveaux_v11
        vus = repere["vus"]
        attente = repere["attente"]
        if vus is None:
            # Installation du repère initial, sans faux "nouveaux".
            # Une recherche incomplète ne devient jamais le repère initial.
            if liens_actuels and not st.session_state.get("recherche_sources_en_erreur_v11"):
                reponse = requete_supabase("/auth/v1/user", "PUT", {
                    "data": {
                        "concours_vus_v11": sorted(liens_actuels)[-1000:],
                        "concours_nouveaux_en_attente_v11": [],
                    }
                })
                if not isinstance((reponse or {}).get("user_metadata"), dict):
                    raise RuntimeError("Sauvegarde du repère non confirmée")
                repere["vus"] = set(liens_actuels)
            return set(), True

        ajoutes = liens_actuels - vus
        if ajoutes:
            nouveaux_vus = vus | liens_actuels
            nouveaux_attente = attente | ajoutes
            reponse = requete_supabase("/auth/v1/user", "PUT", {
                "data": {
                    "concours_vus_v11": sorted(nouveaux_vus)[-1000:],
                    "concours_nouveaux_en_attente_v11": sorted(nouveaux_attente)[-500:],
                }
            })
            if not isinstance((reponse or {}).get("user_metadata"), dict):
                raise RuntimeError("Sauvegarde des nouveautés non confirmée")
            repere["vus"] = nouveaux_vus
            repere["attente"] = nouveaux_attente
        return set(repere["attente"]), True
    except Exception:
        st.caption("Le suivi 🆕 est temporairement indisponible. La recherche normale reste active.")
        return set(), False


def marquer_nouveaux_comme_vus():
    """Valide uniquement les nouveaux concours, sans toucher aux participations."""
    reponse = requete_supabase("/auth/v1/user", "PUT", {
        "data": {"concours_nouveaux_en_attente_v11": []}
    })
    if not isinstance((reponse or {}).get("user_metadata"), dict):
        raise RuntimeError("Impossible de confirmer l'enregistrement.")
    if "repere_nouveaux_v11" in st.session_state:
        st.session_state.repere_nouveaux_v11["attente"] = set()


def charger_participations():
    if not st.session_state.get("sb_access_token"):
        return []
    # Un court cache par session évite une requête à chaque clic sur un filtre.
    maintenant = time.time()
    cache = st.session_state.get("cache_participations_v11")
    if (isinstance(cache, dict)
            and cache.get("jeton") == st.session_state.get("sb_access_token")
            and maintenant - cache.get("instant", 0) < 90):
        return list(cache["donnees"])
    try:
        donnees = requete_supabase("/rest/v1/participations?select=*&order=created_at.desc") or []
    except RuntimeError:
        # Ne jamais traiter une requête échouée comme un carnet vide.
        if (isinstance(cache, dict)
                and cache.get("jeton") == st.session_state.get("sb_access_token")):
            st.session_state.carnet_en_mode_secours_v11 = True
            return list(cache["donnees"])
        raise
    st.session_state.cache_participations_v11 = {
        "donnees": list(donnees),
        "instant": maintenant,
        "jeton": st.session_state.get("sb_access_token"),
    }
    st.session_state.carnet_en_mode_secours_v11 = False
    return donnees

def sauvegarder_participation(ligne):
    champs = {cle: ligne.get(cle, "") for cle in CHAMPS_CARNET}
    reponse = requete_supabase("/rest/v1/participations", "POST", champs)
    # La prochaine lecture doit contenir la participation fraîchement ajoutée.
    st.session_state.pop("cache_participations_v11", None)
    return reponse

tab1, tab2, tab3, tab4, tab5 = st.tabs(
    ["🔎 Recherche", "🔗 Mes concours", "💡 Réponses", "🎯 Estimation", "📒 Participations"]
)


def statut_deja_joue(concours, historique, aujourdhui):
    """Réinitialise l'indicateur des concours journaliers et mensuels à chaque période."""
    uri = concours["url"].rstrip("/").casefold()
    titre = concours["titre"].strip().casefold()
    periodique = concours["source"]
    for participation in historique:
        p_uri = str(participation.get("url") or "").rstrip("/").casefold()
        p_titre = str(participation.get("concours") or "").strip().casefold()
        if not ((uri and p_uri == uri) or (titre and p_titre == titre)):
            continue
        if periodique.endswith("Journaliers") or periodique.endswith("Mensuels"):
            try:
                jour_joue = date.fromisoformat(str(participation.get("date_participation") or "")[:10])
            except ValueError:
                continue
            if periodique.endswith("Journaliers") and jour_joue != aujourdhui:
                continue
            if periodique.endswith("Mensuels") and (jour_joue.year, jour_joue.month) != (aujourdhui.year, aujourdhui.month):
                continue
        return True
    return False


@st.fragment(run_every="30m")
def afficher_liste_concours():
    st.subheader("🔎 Concours ouverts aux Belges")
    st.caption("✅ V11 — Concours officiels en priorité, Fou de Concours facultatif (sans Qu4tre)")
    st.caption("Sources officielles : Radio Contact, Nostalgie, FUN Radio, NRJ Belgique, RTLplay et une sélection vérifiée. Recherche renouvelée toutes les 30 minutes tant que la V11 reste ouverte.")
    mode_concours = st.radio(
        "Où chercher les concours ?",
        ["🔗 Liens directs des organisateurs", "🌐 Liens directs + Fou de Concours"],
        index=0, key="mode_sources_directes_v11",
    )
    inclure_forum = mode_concours.endswith("Fou de Concours")
    if inclure_forum:
        st.caption("Les discussions Fou de Concours peuvent nécessiter une connexion sur le forum.")
    else:
        st.caption("Ces liens mènent aux pages officielles. Certains concours peuvent demander un compte ou un SMS payant.")
    origine = st.selectbox(
        "Origine des concours",
        ["Tous les concours pour les Belges", "Organisés en Belgique", "Organisés à l'étranger",
         "Journaliers", "Mensuels", "Radio Contact", "Nostalgie", "FUN Radio", "NRJ Belgique", "RTLplay"],
        key="origine_forum_sans_qu4tre_v11"
    )
    cat = st.selectbox("Catégorie", CATEGORIES, key="cat_forum")
    mots = st.text_input("Filtrer par mot-clé", key="filtre_forum")
    masquer = st.checkbox("Masquer les concours terminés", value=True, key="masquer_expires")
    # Nouveaux identifiants : ne pas hériter d'une ancienne case désactivée.
    masquer_joues = st.checkbox("Masquer les concours déjà joués", value=True, key="masquer_deja_joues_auto_v11")
    masquer_ignores = st.checkbox("Masquer les concours sans intérêt", value=True, key="masquer_concours_ignores_auto_v11")
    nouveaux_seulement = st.checkbox("🆕 Afficher seulement les nouveaux concours", value=False, key="filtrer_nouveaux_v11")
    connecte = bool(st.session_state.get("sb_access_token"))
    historique = []
    historique_ok = False
    ignores = set(st.session_state.get("concours_ignores_v11") or [])
    ignores_ok = False
    if connecte:
        try:
            historique = charger_participations()
            historique_ok = True
            if st.session_state.get("carnet_en_mode_secours_v11"):
                st.warning("Supabase répond momentanément mal. Les concours joués restent masqués grâce au dernier historique chargé ; les participations récentes seront vérifiées à la reconnexion.")
        except RuntimeError as erreur:
            st.warning("⚠️ Le suivi des concours joués est temporairement inaccessible : " + str(erreur))
            st.info("Les données du carnet ne sont pas effacées. Évite de rejouer un concours avant le retour de Supabase.")
        try:
            ignores = lire_concours_ignores()
            st.session_state.concours_ignores_v11 = ignores
            ignores_ok = True
        except RuntimeError:
            st.caption("Impossible de retrouver pour le moment les concours masqués.")
    else:
        st.info("Pour enregistrer et retrouver les concours déjà joués, connecte-toi d'abord dans l'onglet 📒 Participations.")
    if connecte:
        with st.expander("🧹 Nettoyer les anciens concours retirés du forum"):
            st.caption(
                "Nettoie seulement les anciennes adresses Fou de Concours dans "
                "les listes « pas intéressée », « déjà vus » et « nouveaux ». "
                "Le carnet des participations n'est jamais modifié."
            )
            if st.button("🔎 Vérifier les anciennes adresses", key="apercu_anciens_fdc_v11"):
                try:
                    anciennes = apercu_nettoyage_anciens_concours()
                    st.session_state.apercu_anciens_fdc_v11 = {
                        cle: len(valeurs) for cle, valeurs in anciennes.items()
                    }
                except RuntimeError as erreur:
                    st.warning("Supabase ne permet pas encore le nettoyage : " + str(erreur))
            apercu = st.session_state.get("apercu_anciens_fdc_v11")
            if isinstance(apercu, dict):
                total = sum(apercu.values())
                st.write(f"**{total} anciennes adresse(s) retrouvée(s)**")
                st.caption(
                    "Les concours récents, les autres concours refusés et "
                    "toutes tes participations sont conservés."
                )
                if total and st.button("✅ Supprimer uniquement ces anciennes adresses", key="confirmer_nettoyage_fdc_v11"):
                    try:
                        compteurs = nettoyer_anciennes_adresses_fdc()
                        st.session_state.pop("apercu_anciens_fdc_v11", None)
                        st.success(
                            f"{sum(compteurs.values())} anciennes adresse(s) retirée(s) des listes."
                        )
                        st.rerun(scope="fragment")
                    except RuntimeError as erreur:
                        st.error("Nettoyage non confirmé : " + str(erreur))
    if st.button("🔄 Actualiser maintenant", key="rafraichir_forum"):
        chercher_foudeconcours.clear()
        decouvrir_rubriques_fdc.clear()
        sources_regulieres.clear()
        chercher_sources_belges.clear()
    liste, erreurs = chercher(inclure_forum=inclure_forum)
    # Une panne des sites ne doit jamais modifier le repère de nouveautés.
    if liste:
        st.session_state.recherche_sources_en_erreur_v11 = bool(erreurs)
        nouveaux_concours, nouveautes_disponibles = reperer_nouveaux_concours(liste)
    else:
        nouveaux_concours, nouveautes_disponibles = set(), False
    if nouveautes_disponibles:
        st.caption(f"🆕 {len(nouveaux_concours)} nouveau(x) concours en attente de lecture.")
        st.caption("Coche « 🆕 Afficher seulement les nouveaux concours » ci-dessus pour les voir.")
        if nouveaux_concours:
            if st.button("✅ J'ai vu ces nouveautés", key="marquer_nouveaux_lus_v11"):
                try:
                    marquer_nouveaux_comme_vus()
                    st.rerun(scope="fragment")
                except RuntimeError as erreur:
                    st.error("Impossible d'enregistrer la lecture : " + str(erreur))
        else:
            st.caption("Les prochains concours ajoutés seront signalés ici.")
    if connecte and ignores_ok and ignores:
        with st.expander(f"🚫 Concours sans intérêt ({len(ignores)})"):
            st.caption("Ces choix sont conservés dans ton compte. Tu peux réafficher un concours à tout moment.")
            if st.button("↩️ Réafficher tous les concours masqués", key="retablir_concours_ignores"):
                try:
                    enregistrer_concours_ignores(set())
                    st.rerun(scope="fragment")
                except RuntimeError as erreur:
                    st.error(str(erreur))
    if erreurs:
        st.warning("⚠️ Certains sites de concours sont momentanément inaccessibles à la recherche automatique : " + ", ".join(dict.fromkeys(erreurs)) + ". Ce n'est pas un problème de ton carnet.")
        st.caption("Tu peux toujours ouvrir les sites directement. La V11 réessaiera à la prochaine actualisation.")
        if any(x.startswith("Fou de Concours") for x in erreurs):
            st.link_button("🌐 Voir les concours belges sur Fou de Concours",
                           "https://www.foudeconcours.com/")
        if "Radio Contact" in erreurs:
            st.link_button("🌐 Voir les concours Radio Contact",
                           "https://www.radiocontact.be/concours/")
        if "Fou de Concours — Journaliers" in erreurs:
            st.link_button("Consulter les journaliers sur le forum",
                "https://www.foudeconcours.com/forums/concours-reguliers.26/")
        if "Fou de Concours — Mensuels" in erreurs:
            st.link_button("Consulter les mensuels sur le forum",
                "https://www.foudeconcours.com/forums/concours-reguliers.26/")
    nb_belges = sum(1 for x in liste if x["source"] == "Fou de Concours — Belgique")
    nb_etrangers = sum(1 for x in liste if x["source"] == "Fou de Concours — Étranger pour les Belges")
    nb_journaliers = sum(1 for x in liste if x["source"] == "Fou de Concours — Journaliers")
    nb_mensuels = sum(1 for x in liste if x["source"] == "Fou de Concours — Mensuels")
    nb_radio = sum(1 for x in liste if x["source"] == "Radio Contact")
    nb_nostalgie = sum(1 for x in liste if x["source"] == "Nostalgie")
    nb_funradio = sum(1 for x in liste if x["source"] == "FUN Radio")
    nb_nrj = sum(1 for x in liste if x["source"] == "NRJ Belgique")
    nb_rtlplay = sum(1 for x in liste if x["source"] == "RTLplay")
    nb_autres_directs = sum(1 for x in liste if x["source"] in ("Matelec", "Info-Lux", "CarCentrale", "Flaronis"))
    st.caption(
        f"Trouvés : {nb_radio} Radio Contact, {nb_nostalgie} Nostalgie, "
        f"{nb_funradio} FUN Radio, {nb_nrj} NRJ Belgique, "
        f"{nb_rtlplay} RTLplay, "
        f"{nb_autres_directs} autres liens officiels vérifiés ; {nb_belges} belges FDC, "
        f"{nb_etrangers} étrangers FDC, {nb_journaliers} journaliers FDC, "
        f"{nb_mensuels} mensuels FDC (avant filtrage)."
    )
    if inclure_forum and nb_etrangers == 0:
        st.warning("Aucun concours étranger récupéré pour le moment. La rubrique peut être indisponible.")
        st.link_button("Voir la rubrique étrangère sur le forum",
            "https://www.foudeconcours.com/forum/concours/concours-%C3%A3%C2%A9trangers-pour-les-belges")
    aujourdhui = date.today()
    affichables = []
    for concours in liste:
        if origine == "Organisés en Belgique" and concours["source"] not in (
            "Fou de Concours — Belgique", "Radio Contact", "Nostalgie", "FUN Radio", "NRJ Belgique", "RTLplay", "Matelec", "Info-Lux", "CarCentrale", "Flaronis"
        ):
            continue
        if origine == "Organisés à l'étranger" and concours["source"] != "Fou de Concours — Étranger pour les Belges":
            continue
        if origine == "Journaliers" and concours["source"] != "Fou de Concours — Journaliers":
            continue
        if origine == "Mensuels" and concours["source"] != "Fou de Concours — Mensuels":
            continue
        if origine in ("Radio Contact", "Nostalgie", "FUN Radio", "NRJ Belgique", "RTLplay") and concours["source"] != origine:
            continue
        limite = concours.get("limite_calculee")
        if masquer and limite and limite < aujourdhui and concours["source"] not in (
            "Fou de Concours — Journaliers", "Fou de Concours — Mensuels"
        ):
            continue
        if cat != "Toutes" and concours["categorie"] != cat:
            continue
        if mots and mots.casefold() not in concours["titre"].casefold():
            continue
        if masquer_joues and historique_ok and statut_deja_joue(concours, historique, aujourdhui):
            continue
        if masquer_ignores and concours["url"] in ignores:
            continue
        if nouveaux_seulement and concours["url"].rstrip("/") not in nouveaux_concours:
            continue
        affichables.append(concours)
    st.write(f"**{len(affichables)} concours affiché(s)**")
    if not liste:
        st.error("Aucun résultat n'a pu être récupéré actuellement. Les sites sources peuvent bloquer temporairement les recherches automatiques.")
        st.caption("Réessaie avec « 🔄 Actualiser maintenant » plus tard. Tes participations et tes concours masqués sont conservés.")
    elif not affichables:
        if nouveaux_seulement:
            st.info("Aucun concours marqué 🆕 en attente. Décoche « 🆕 Afficher seulement les nouveaux concours » pour voir les autres.")
        else:
            st.info("Aucun concours ne correspond aux filtres actuels. Essaie « Tous les concours pour les Belges », « Toutes » et un mot-clé vide.")
    taille_page = 12
    pages = max(1, (len(affichables) + taille_page - 1) // taille_page)
    numero_page = st.selectbox(
        "Page des concours", range(1, pages + 1),
        format_func=lambda n: f"Page {n} sur {pages}",
        key="page_concours"
    )
    debut_page = (numero_page - 1) * taille_page
    a_afficher = affichables[debut_page:debut_page + taille_page]
    # Les liens directs sont recherchés à la demande : ne plus bloquer
    # toute la liste sur 12 lectures externes lentes ou indisponibles.
    for i, concours in enumerate(a_afficher, start=debut_page):
        with st.container(border=True):
            st.write("**" + concours["titre"] + "**")
            if concours["url"].rstrip("/") in nouveaux_concours:
                st.caption("🆕 Nouveau depuis ta dernière visite")
            st.caption(concours["categorie"] + " — " + concours["source"])
            if connecte and ignores_ok:
                if concours["url"] in ignores:
                    st.caption("🚫 Tu avais indiqué ne pas être intéressée.")
                    if st.button("↩️ Remettre ce concours", key=f"remettre_ignore_{i}"):
                        try:
                            nouveaux = ignores - {concours["url"]}
                            enregistrer_concours_ignores(nouveaux)
                            st.rerun(scope="fragment")
                        except RuntimeError as erreur:
                            st.error(str(erreur))
                elif st.button("🚫 Pas intéressée", key=f"ignorer_concours_{i}"):
                    try:
                        nouveaux = ignores | {concours["url"]}
                        enregistrer_concours_ignores(nouveaux)
                        st.rerun(scope="fragment")
                    except Exception as erreur:
                        st.error("Impossible de masquer ce concours : " + str(erreur))
            if historique_ok:
                deja_joue = statut_deja_joue(concours, historique, aujourdhui)
                if deja_joue:
                    if concours["source"].endswith("Journaliers"):
                        st.success("✅ Déjà joué aujourd'hui")
                    elif concours["source"].endswith("Mensuels"):
                        st.success("✅ Déjà joué ce mois-ci")
                    else:
                        st.success("✅ Déjà participé")
                else:
                    if st.button("✅ Marquer comme joué", key=f"marquer_joue_{i}"):
                        ligne = {
                            "concours": concours["titre"],
                            "url": concours["url"],
                            "source": concours["source"],
                            "date_participation": aujourdhui.isoformat(),
                            "nombre_envoye": "",
                            "question_subsidiaire": "",
                            "notes": "Marqué comme joué depuis la recherche",
                        }
                        try:
                            sauvegarder_participation(ligne)
                            st.success("Participation enregistrée dans ton carnet !")
                            st.rerun(scope="fragment")
                        except RuntimeError as erreur:
                            st.error("Enregistrement impossible : " + str(erreur))
            limite = concours.get("limite_calculee")
            if limite:
                st.write("📅 Date du titre :", limite.strftime("%d/%m/%Y"))
                st.caption("Date déduite du titre du forum : vérifier le règlement, surtout si l'année n'est pas indiquée.")
                if limite < aujourdhui:
                    st.write("🔴 Date dépassée")
            else:
                st.write("🟡 Date inconnue : vérifier la fin du concours")
            if concours["source"] in ("Fou de Concours — Journaliers", "Fou de Concours — Mensuels"):
                st.caption("Concours récurrent : la date du titre peut concerner une édition passée.")
            lien_confirme = lien_direct_confirme(concours)
            if concours.get("lien_direct_officiel"):
                st.link_button("🌐 Ouvrir la page officielle du concours",
                               concours["url"], key=f"radio_{i}")
                if concours["source"] == "Flaronis":
                    st.caption("Participation gratuite possible par e-mail ou inscription newsletter. Vérifie les conditions officielles avant de participer.")
                elif concours["source"] == "CarCentrale":
                    st.caption("Formulaire gratuit : confirme ta participation par e-mail. Une seule participation par personne.")
                else:
                    st.caption("Vérifie les dates et les conditions sur le site officiel : un compte ou un SMS payant peut être nécessaire.")
            elif lien_confirme:
                if lien_confirme["fin"] >= aujourdhui:
                    st.link_button("🌐 Participer directement sur Moustique",
                                   lien_confirme["lien"], key=f"direct_valide_{i}")
                    st.caption("Lien fourni pour cette édition du concours, jusqu'au 17/11/2026.")
                else:
                    st.caption("Le lien direct connu correspond à une ancienne édition.")
            else:
                with st.expander("🔗 Rechercher le lien direct de ce concours"):
                    st.info(
                        "🔒 Le nouveau Fou de Concours réserve parfois le lien direct aux membres connectés. "
                        "La V11 ne peut pas lire une page protégée avec ta connexion Safari."
                    )
                    st.link_button(
                        "🔐 Ouvrir la discussion et me connecter au forum",
                        concours["url"], key=f"fdc_connexion_{i}"
                    )
                    st.caption(
                        "Sur le forum, connecte-toi puis ouvre le lien de participation dans la discussion. "
                        "Si tu utilises l’icône de la V11 sur l’écran d’accueil, "
                        "il peut être nécessaire de te connecter séparément dans Safari."
                    )
                    st.caption("Tu peux aussi tenter la recherche automatique ci-dessous ; elle ne fonctionne que si le lien est public.")
                    if st.button("🔎 Chercher le lien direct", key=f"chercher_lien_{i}"):
                        with st.spinner("Recherche du lien direct…"):
                            externes = liens_sans_erreur(concours["url"])
                        if len(externes) == 1:
                            st.link_button("🌐 Ouvrir le site du concours (à vérifier)",
                                           externes[0], key=f"externe_{i}")
                        elif len(externes) > 1:
                            st.caption("🔗 Plusieurs liens trouvés dans la discussion :")
                            for j, externe in enumerate(externes):
                                domaine = urlparse(externe).hostname or "Site externe"
                                st.link_button("🌐 " + domaine + " (à vérifier)",
                                               externe, key=f"externe_{i}_{j}")
                        else:
                            st.caption("🔒 Aucun lien public trouvé. Connecte-toi sur Fou de Concours avec le bouton ci-dessus pour lire la discussion.")
                        st.caption("Vérifie la page et les conditions avant de participer.")
            if not concours.get("lien_direct_officiel"):
                st.link_button("Voir la discussion sur Fou de Concours", concours["url"], key=f"fdc_{i}")
    st.caption("Le bouton « Marquer comme joué » enregistre la participation sans numéro subsidiaire. Pour conserver le nombre envoyé, utilise plutôt l'onglet 🎯 Estimation. Les concours journaliers redeviennent disponibles le lendemain et les mensuels le mois suivant.")
    st.caption("Les concours sans date lisible restent visibles. Ton historique de participations n'est jamais supprimé par ce filtre.")

with tab1:
    afficher_liste_concours()

with tab2:
    st.subheader("Ajouter mes concours")
    nom = st.text_input("Nom du concours")
    url = st.text_input("Adresse du concours")
    fin = st.date_input("Date limite vérifiée")
    if st.button("➕ Ajouter"):
        if nom.strip() and url.startswith("https://"):
            st.session_state.mes_concours.append((nom, url, fin))
            st.success("Concours ajouté pour cette session.")
        else:
            st.warning("Indique un nom et un lien https://")
    for i, (n, u, d) in enumerate(st.session_state.mes_concours):
        st.write("**" + n + "** — " + d.strftime("%d/%m/%Y"))
        st.link_button("Ouvrir", u, key=f"perso_{i}")
    st.caption("La liste personnelle n'est pas sauvegardée durablement.")

@st.cache_data(ttl=86400, show_spinner=False)
def chercher_pistes_reponse_wikipedia(question):
    """Résultats documentés, jamais une réponse inventée ou une fausse certitude."""
    base = "https://fr.wikipedia.org/w/api.php"
    entetes = {"User-Agent": "ConcoursBelgiqueV11/1.0 (recherche encyclopedique)"}

    def api(parametres):
        adresse = base + "?" + "&".join(
            quote_plus(str(cle)) + "=" + quote_plus(str(valeur))
            for cle, valeur in parametres.items()
        )
        with urlopen(Request(adresse, headers=entetes), timeout=7) as reponse:
            return json.loads(reponse.read(600000).decode("utf-8"))

    recherche = api({
        "action": "query", "list": "search", "srsearch": question[:250],
        "srlimit": 4, "srnamespace": 0, "format": "json", "utf8": 1,
    })
    trouves = (recherche.get("query") or {}).get("search") or []
    if not trouves:
        return []
    ids = [str(x["pageid"]) for x in trouves[:3] if x.get("pageid")]
    if not ids:
        return []
    details = api({
        "action": "query", "prop": "extracts|info",
        "exintro": 1, "explaintext": 1, "inprop": "url",
        "pageids": "|".join(ids), "format": "json", "utf8": 1,
    })
    pages = (details.get("query") or {}).get("pages") or {}
    pistes = []
    for identifiant in ids:
        page = pages.get(identifiant) or {}
        extrait = " ".join((page.get("extract") or "").split())
        if not extrait:
            continue
        pistes.append({
            "titre": page.get("title") or "Article Wikipédia",
            "extrait": extrait[:650],
            "url": page.get("fullurl") or
                   ("https://fr.wikipedia.org/?curid=" + identifiant),
        })
    return pistes


with tab3:
    st.subheader("💡 Aide aux réponses des concours")
    st.caption(
        "Copie une question : la V11 recherche des informations dans Wikipédia "
        "et te donne des liens pour vérifier. Elle ne peut pas garantir la réponse."
    )
    with st.form("formulaire_reponse_v11"):
        q = st.text_area(
            "Question du concours",
            placeholder="Exemple : Dans quelle ville se trouve l'Atomium ?",
            height=110, key="question_reponse_v11",
        )
        site_concours = st.text_input(
            "Site organisateur ou nom de la marque (facultatif)",
            placeholder="Exemple : Radio Contact",
            key="site_question_reponse_v11",
        )
        lancer = st.form_submit_button("🔎 Rechercher des pistes de réponse")
    if lancer:
        if not q.strip():
            st.warning("Écris d'abord la question du concours.")
        else:
            st.session_state.question_recherche_v11 = q.strip()
            st.session_state.site_recherche_v11 = site_concours.strip()
            with st.spinner("Recherche d'informations…"):
                try:
                    st.session_state.pistes_reponse_v11 = chercher_pistes_reponse_wikipedia(q.strip())
                    st.session_state.erreur_reponse_v11 = False
                except (HTTPError, URLError, TimeoutError, ValueError, KeyError, OSError):
                    st.session_state.pistes_reponse_v11 = []
                    st.session_state.erreur_reponse_v11 = True

    question_affichee = st.session_state.get("question_recherche_v11", "")
    if question_affichee:
        st.markdown("#### Résultats à vérifier")
        if st.session_state.get("erreur_reponse_v11"):
            st.warning("La recherche automatique est temporairement indisponible.")
        pistes = st.session_state.get("pistes_reponse_v11") or []
        if pistes:
            st.info(
                "Ce sont des informations encyclopédiques, pas une réponse "
                "automatiquement validée pour le concours. Vérifie le contexte et la date."
            )
            for piste in pistes:
                with st.expander("📖 " + piste["titre"], expanded=False):
                    st.write(piste["extrait"])
                    st.link_button("🔗 Vérifier la source Wikipédia", piste["url"])
                    st.caption("Tu peux sélectionner le texte ci-dessus pour le copier.")
        elif not st.session_state.get("erreur_reponse_v11"):
            st.info("Aucune information encyclopédique trouvée. Essaie une recherche ciblée ci-dessous.")

        recherche_site = st.session_state.get("site_recherche_v11", "")
        if recherche_site:
            st.link_button(
                "🔍 Rechercher sur le site ou la marque",
                "https://www.google.com/search?q=" +
                quote_plus(question_affichee + " " + recherche_site),
            )
        st.link_button(
            "🌐 Vérifier la question complète sur Internet",
            "https://www.google.com/search?q=" + quote_plus(question_affichee),
        )
        st.caption(
            "Pour une question liée à une promotion, un règlement, un prix ou une "
            "actualité récente, privilégie le site officiel de l'organisateur."
        )


def categorie_cadeau_estimee(titre):
    """Catégorie indicative fondée sur le titre, jamais sur une valeur inventée."""
    t = titre.casefold()
    groupes = (
        ("Voyage ou séjour", ("voyage", "séjour", "sejour", "week-end", "vacances", "croisière", "croisiere", "hôtel", "hotel")),
        ("Voiture ou gros équipement", ("voiture", "auto ", "véhicule", "vehicule", "scooter", "vélo électrique", "velo electrique", "moto", "cuisine équipée")),
        ("High-tech", ("iphone", "smartphone", "tablette", "ipad", "ordinateur", "console", "playstation", "ps5", "télévision", "tv ", "casque")),
        ("Bon d'achat ou argent", ("bon d'achat", "carte cadeau", "chèque", "cheque", "euros", "cash", "argent")),
        ("Spectacle, cinéma ou billets", ("cinéma", "cinema", "concert", "festival", "spectacle", "place", "billet", "ticket", "entrée", "entree")),
        ("Produit ou coffret", ("coffret", "panier", "produit", "parfum", "beauté", "beaute", "chocolat", "livre", "repas")),
    )
    for categorie_nom, mots in groupes:
        if any(mot in t for mot in mots):
            return categorie_nom
    return "Autre cadeau / inconnu"


def profil_organisateur_estimation(concours):
    """L'adresse du forum n'identifie PAS l'organisateur du concours."""
    if not concours:
        return "Site local ou petit organisateur", False
    hote = (urlparse(str(concours.get("url") or "")).hostname or "").casefold()
    if hote.startswith("www."):
        hote = hote[4:]
    if hote == "radiocontact.be":
        return "Média / radio à large audience", True
    # Le forum n'est pas l'organisateur du concours.
    return "Site local ou petit organisateur", False


with tab4:
    st.subheader("🎯 Aide aux questions subsidiaires")
    st.info("Ces nombres sont des estimations fondées sur des hypothèses, pas des données réelles du concours.")
    st.markdown("#### 1. Choisir le concours")
    concours_disponibles, erreurs_estimation = chercher(inclure_forum=False)
    concours_disponibles = list(concours_disponibles)
    for nom_perso, url_perso, date_perso in st.session_state.mes_concours:
        concours_disponibles.append({
            "titre": nom_perso, "url": url_perso,
            "source": "Mes concours", "date_verifiee": date_perso
        })
    options_concours = ["— Choisir un concours —"] + [
        f"{i + 1}. {c['titre']} — {c['source']}"
        for i, c in enumerate(concours_disponibles)
    ]
    selection = st.selectbox(
        "Sélectionne ton concours dans la liste",
        range(len(options_concours)),
        format_func=lambda i: options_concours[i],
        key="sub_concours"
    )
    concours_choisi = concours_disponibles[selection - 1] if selection else None
    if concours_choisi:
        st.write("**Concours choisi :**", concours_choisi["titre"])
        st.caption("Source : " + concours_choisi["source"])
        st.link_button("🔗 Ouvrir ce concours", concours_choisi["url"])
        if concours_choisi.get("date_verifiee"):
            st.write("📅 Date enregistrée :", concours_choisi["date_verifiee"].strftime("%d/%m/%Y"))
        elif concours_choisi.get("date_titre"):
            st.write("📅 Date dans le titre :", concours_choisi["date_titre"], "— à confirmer")
        else:
            st.caption("Date limite à consulter dans le règlement.")
        st.caption("Le titre et le lien sont repris automatiquement. La question subsidiaire reste à coller si tu veux l'analyser.")
    else:
        st.caption("Choisis d'abord un concours pour savoir auquel correspond ton estimation.")
    st.markdown("#### 2. Préparer la réponse")
    choix_sub = st.radio(
        "Choisis ton aide",
        ["🎲 Proposer un nombre", "📋 Coller ma question"],
        horizontal=False, key="choix_sub"
    )
    if choix_sub == "📋 Coller ma question":
        question_sub = st.text_area(
            "Copie ici la question subsidiaire complète",
            placeholder="Exemple : Combien de participations valables recevrons-nous avant le 30 novembre ?",
            height=110, key="question_sub"
        )
        if question_sub.strip():
            t = question_sub.casefold()
            nb = bool(re.search(r"combien|nombre|total|quantité", t))
            participants = bool(re.search(
                r"particip|réponse|inscri|joueur|bulletin|formulaire|personne|candidat",
                t
            ))
            if nb and participants:
                st.success("Cette question semble concerner le nombre de participations ou de réponses.")
                st.write("Tu peux utiliser l'estimation ci-dessous, puis ajuster les hypothèses.")
            elif nb:
                st.warning(
                    "Cette question demande un nombre, mais pas forcément un nombre de participants. "
                    "L'estimation ci-dessous n'est valable que pour des participations ou des réponses. "
                    "Pour une quantité différente (poids, ventes, objets...), il faut des données adaptées."
                )
            else:
                st.warning(
                    "Je ne peux pas reconnaître automatiquement le type de cette question. "
                    "Vérifie si elle demande bien un nombre de participations avant d'utiliser le calcul."
                )
        else:
            st.caption("Colle ta question pour savoir si cette estimation convient.")
    else:
        st.write("Choisis quelques hypothèses : l'application te proposera un nombre.")

    debut_sub = st.date_input("Date de début du concours", value=date.today(), key="sub_debut")
    fin_sub = st.date_input(
        "Date de fin du concours",
        value=date.fromordinal(date.today().toordinal() + 14),
        key="sub_fin"
    )
    st.markdown("#### 3. Affiner selon le site et le cadeau")
    profil_suggere, organisateur_identifie = profil_organisateur_estimation(concours_choisi)
    profils = [
        "Site local ou petit organisateur",
        "Site régional ou marque spécialisée",
        "Média / radio à large audience",
        "Grande marque ou concours national",
    ]
    if concours_choisi and not organisateur_identifie:
        st.caption(
            "⚠️ Le lien Fou de Concours désigne le forum, pas le site organisateur. "
            "Choisis ci-dessous la taille réelle du site qui offre le cadeau."
        )
    else:
        st.caption("Profil proposé d'après le domaine officiel du concours. Tu peux le modifier.")
    organisateur = st.selectbox(
        "Site organisateur (audience estimée)",
        profils,
        index=profils.index(profil_suggere),
        key=f"sub_organisateur_{selection}",
    )
    visites_jour = {
        "Site local ou petit organisateur": 300,
        "Site régional ou marque spécialisée": 1300,
        "Média / radio à large audience": 6000,
        "Grande marque ou concours national": 15000,
    }[organisateur]

    cadeaux = [
        "Autre cadeau / inconnu",
        "Spectacle, cinéma ou billets",
        "Produit ou coffret",
        "Bon d'achat ou argent",
        "High-tech",
        "Voyage ou séjour",
        "Voiture ou gros équipement",
    ]
    cadeau_suggere = categorie_cadeau_estimee(concours_choisi["titre"] if concours_choisi else "")
    cadeau = st.selectbox(
        "Type de cadeau à gagner",
        cadeaux,
        index=cadeaux.index(cadeau_suggere),
        key=f"sub_cadeau_{selection}",
    )
    attrait_cadeau = {
        "Autre cadeau / inconnu": 1.0,
        "Spectacle, cinéma ou billets": 0.7,
        "Produit ou coffret": 0.9,
        "Bon d'achat ou argent": 1.25,
        "High-tech": 1.5,
        "Voyage ou séjour": 1.9,
        "Voiture ou gros équipement": 2.6,
    }[cadeau]

    valeur_cadeau = st.number_input(
        "Valeur approximative du lot (€) — facultatif",
        min_value=0, max_value=100000, value=0, step=25,
        help="0 = valeur inconnue. Indique uniquement un montant présent dans le concours ou que tu connais.",
        key=f"sub_valeur_cadeau_{selection}",
    )
    valeur_facteur = 1.0 if valeur_cadeau == 0 else min(1.7, max(0.7, (valeur_cadeau / 150) ** 0.18))
    difficulte = st.selectbox(
        "Difficulté de participation",
        ["Formulaire simple", "Questions à rechercher", "Achat ou effort particulier"],
        key=f"sub_difficulte_{selection}",
    )
    effort_facteur = {
        "Formulaire simple": 1.0,
        "Questions à rechercher": 0.6,
        "Achat ou effort particulier": 0.2,
    }[difficulte]
    st.caption(
        f"Hypothèse de départ : {visites_jour:,} visites par jour sur la page du concours "
        "(valeur illustrative, pas une audience mesurée)."
    )
    participation = st.slider(
        "Part supposée de visiteurs participant (%)",
        0.1, 10.0, 2.0, step=0.1, key="sub_taux"
    )
    if st.button("🏆 Proposer mon nombre", key="sub_calcul"):
        jours = (fin_sub - debut_sub).days + 1
        if not concours_choisi:
            st.warning("Choisis d’abord un concours dans la liste.")
        elif jours < 1:
            st.error("La date de fin doit être après la date de début.")
        elif choix_sub == "📋 Coller ma question" and not question_sub.strip():
            st.warning("Colle d'abord ta question subsidiaire.")
        elif choix_sub == "📋 Coller ma question" and not (
            re.search(r"combien|nombre|total|quantité", question_sub.casefold())
            and re.search(r"particip|réponse|inscri|joueur|bulletin|formulaire|personne|candidat", question_sub.casefold())
        ):
            st.warning("Je ne propose pas de nombre : il faut d'abord vérifier la nature de cette question.")
        else:
            # Modèle d'hypothèses : audience du site x attrait du cadeau x effort.
            # Le nombre reste une estimation et n'est jamais présenté comme observé.
            estimation = max(1, round(
                jours * visites_jour * participation / 100
                * attrait_cadeau * valeur_facteur * effort_facteur
            ))
            bas = max(1, round(estimation * 0.3))
            haut = max(bas + 1, round(estimation * 2.5))
            st.metric("Nombre central estimé", f"{estimation:,}".replace(",", " "))
            st.write(f"Durée : {jours} jours")
            st.write("Site :", organisateur)
            st.write("Cadeau :", cadeau)
            st.write("Scénario bas :", f"{bas:,}".replace(",", " "))
            st.write("Scénario haut :", f"{haut:,}".replace(",", " "))
            st.caption(
                "Calcul : durée × audience hypothétique du site × taux de participation "
                "× attrait du cadeau × valeur du lot (si connue) × difficulté."
            )
            st.warning(
                "Attention : ces chiffres ne proviennent pas des statistiques du concours. "
                "Le résultat peut être très différent du nombre réel, particulièrement "
                "si une personne peut participer plusieurs fois."
            )

    st.markdown("#### 4. Enregistrer ma participation")
    if concours_choisi:
        st.caption("Écris le nombre que tu as réellement envoyé au concours.")
        nombre_envoye = st.text_input("Nombre envoyé", key="sub_nombre_envoye")
        date_envoi = st.date_input("Date de participation", value=date.today(), key="sub_date_envoi")
        notes_sub = st.text_area("Notes (facultatif)", key="sub_notes")
        if st.button("💾 Enregistrer ma participation", key="sub_sauver"):
            ligne = {
                "concours": concours_choisi["titre"],
                "url": concours_choisi["url"],
                "source": concours_choisi["source"],
                "date_participation": date_envoi.isoformat(),
                "nombre_envoye": nombre_envoye.strip(),
                "question_subsidiaire": st.session_state.get("question_sub", "").strip() if choix_sub == "📋 Coller ma question" else "",
                "notes": notes_sub.strip(),
            }
            if not st.session_state.get("sb_access_token"):
                st.warning("Connecte-toi d'abord dans l'onglet 📒 Participations. Rien n'a été enregistré.")
            else:
                try:
                    sauvegarder_participation(ligne)
                    st.success("Participation sauvegardée automatiquement dans ton carnet privé !")
                except RuntimeError as e:
                    st.error(str(e) + " Rien n'a été confirmé comme enregistré.")
    else:
        st.caption("Choisis d'abord un concours pour enregistrer ta participation.")


with tab5:
    st.subheader("📒 Mon carnet privé de participations")
    base, cle = configuration_supabase()
    if not base or not cle:
        st.warning("La connexion à Supabase n'est pas encore configurée. Il faut renseigner SUPABASE_URL et SUPABASE_PUBLISHABLE_KEY dans les Secrets de cette application Streamlit.")
        st.info("Ton ancienne V10 et ta sauvegarde CSV restent disponibles.")
    else:
        if not st.session_state.get("sb_access_token"):
            st.write("Connecte-toi avec ton compte Supabase.")
            st.caption("Après la connexion, cet appareil pourra te reconnecter automatiquement. Ton mot de passe n'est pas enregistré par l'application.")
            with st.form("connexion_privee", clear_on_submit=True):
                email = st.text_input("Adresse e-mail", key="sb_email")
                mot_de_passe = st.text_input("Mot de passe", type="password", key="sb_password")
                connexion = st.form_submit_button("🔒 Me connecter")
            if connexion:
                try:
                    resultat = requete_supabase(
                        "/auth/v1/token?grant_type=password", "POST",
                        {"email": email.strip(), "password": mot_de_passe},
                        avec_session=False
                    )
                    enregistrer_jetons(resultat)
                    st.success("Connectée !")
                    st.rerun()
                except (RuntimeError, KeyError) as e:
                    st.error("Connexion impossible. Vérifie l'adresse e-mail et le mot de passe.")
        else:
            if st.button("Me déconnecter", key="sb_deconnexion"):
                st.session_state.pop("sb_access_token", None)
                st.session_state.pop("sb_refresh_token", None)
                st.session_state.sb_browser_action = "clear"
                st.session_state.sb_recovery_attempted = True
                st.rerun()
            try:
                carnet = charger_participations()
            except RuntimeError as e:
                carnet = []
                st.error(str(e))
            else:
                st.write(f"**{len(carnet)} participation(s) sauvegardée(s) dans Supabase**")
                recherche = st.text_input("🔎 Rechercher un concours", key="sb_recherche")
                for p in carnet:
                    if recherche and recherche.casefold() not in (str(p.get("concours") or "") + " " + str(p.get("nombre_envoye") or "")).casefold():
                        continue
                    with st.container(border=True):
                        st.write("**" + str(p.get("concours") or "Sans titre") + "**")
                        st.caption("Participation le " + str(p.get("date_participation") or "?"))
                        st.write("Nombre envoyé :", p.get("nombre_envoye") or "Non indiqué")
                        if p.get("question_subsidiaire"):
                            st.write("Question :", p["question_subsidiaire"])
                        if p.get("notes"):
                            st.write("Notes :", p["notes"])
                        if str(p.get("url") or "").startswith("https://"):
                            st.link_button("Voir le concours", p["url"], key="lien_db_" + str(p["id"]))
                        if st.button("🗑️ Supprimer cette participation", key="del_db_" + str(p["id"])):
                            try:
                                from urllib.parse import quote
                                requete_supabase("/rest/v1/participations?id=eq." + quote(str(p["id"]), safe=""), "DELETE")
                                st.success("Participation supprimée.")
                                st.rerun()
                            except RuntimeError as e:
                                st.error(str(e))
                st.download_button(
                    "⬇️ Télécharger une copie CSV",
                    exporter_carnet(carnet),
                    file_name="mes_participations_concours.csv",
                    mime="text/csv", key="sb_export"
                )
                st.markdown("#### Récupérer ton ancien carnet V10")
                st.caption("Tu peux importer ton fichier CSV une seule fois. Les lignes déjà présentes avec les mêmes informations sont ignorées.")
                ancien = st.file_uploader("Choisir le fichier mes_participations_concours.csv", type=["csv"], key="sb_ancien")
                if ancien is not None and st.button("📥 Importer mes anciennes participations", key="sb_importer"):
                    try:
                        lecteur = csv.DictReader(io.StringIO(ancien.getvalue().decode("utf-8-sig")))
                        if not lecteur.fieldnames or not set(CHAMPS_CARNET).issubset(set(lecteur.fieldnames)):
                            st.error("Ce CSV ne correspond pas au carnet V10.")
                        else:
                            existants = {tuple(str(p.get(k) or "") for k in CHAMPS_CARNET) for p in carnet}
                            ajoutes = 0
                            for p in lecteur:
                                ligne = {k: str(p.get(k) or "") for k in CHAMPS_CARNET}
                                signature = tuple(ligne[k] for k in CHAMPS_CARNET)
                                if signature not in existants:
                                    sauvegarder_participation(ligne)
                                    existants.add(signature)
                                    ajoutes += 1
                            st.success(f"{ajoutes} participation(s) importée(s).")
                            st.rerun()
                    except (RuntimeError, UnicodeError, csv.Error, ValueError) as e:
                        st.error("Importation interrompue. Vérifie le fichier, puis recharge le carnet.")
