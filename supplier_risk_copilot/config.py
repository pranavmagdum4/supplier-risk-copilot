"""All model names and paths live here and nowhere else."""

from pathlib import Path

# Models (Vertex AI, global region). gemini-2.5-* is retired: never use it.
MODEL_FAST = "gemini-3.1-flash-lite"  # stable: coordinator, evidence agents, search agent
MODEL_REPORT = "gemini-3-flash-preview"  # preview: reporting agent only, falls back to MODEL_FAST

# Rate limits
MAX_CONCURRENT_MODEL_CALLS = 2
MAX_CONCURRENT_AGENT_RUNS = 2
RETRY_ATTEMPTS = 3  # total tries per model call
RETRY_STATUS_CODES = (429, 503)
# Vertex sometimes returns this 403 transiently; it is retried like a 429. Other 403s fail at once.
TRANSIENT_403_TEXT = "eligible paid billing account"
RETRY_INITIAL_DELAY_S = 2.0
RETRY_EXP_BASE = 2.0
MAX_LLM_CALLS_PER_AGENT_RUN = 25

# --- Evidence relevance: the names that count as "naming the key" -------------------------
# All-caps aliases of 5 letters or fewer (ROC, PRC, ROK, US) are matched case-sensitively.
COUNTRY_ALIASES: dict[str, list[str]] = {
    "Taiwan": ["Taiwan", "Taiwanese", "Taipei", "ROC", "Republic of China"],
    "Malaysia": ["Malaysia", "Malaysian", "Kuala Lumpur"],
    "Vietnam": ["Vietnam", "Viet Nam", "Vietnamese", "Hanoi"],
    "Mexico": ["Mexico", "Mexican"],
    "China": ["China", "Chinese", "PRC", "Beijing", "People's Republic of China"],
    "South Korea": ["South Korea", "Korea", "Korean", "ROK", "Seoul"],
    "Thailand": ["Thailand", "Thai", "Bangkok"],
    "United States": ["United States", "U.S.", "US", "USA", "American", "Washington"],
    "India": ["India", "Indian", "New Delhi"],
}
ITEM_ALIASES: dict[str, list[str]] = {
    "GPU servers": ["GPU server", "GPU", "AI server", "server"],
    "optical transceivers": ["optical transceiver", "transceiver", "optical module", "optical component"],
    "PDUs": ["PDU", "power distribution unit", "power distribution"],
    "cooling units": ["cooling unit", "cooling", "chiller", "CRAC", "HVAC", "air conditioning"],
    "network switches": ["network switch", "switch", "networking equipment"],
    "HDDs": ["HDD", "hard disk", "hard drive", "disk drive"],
}
PORT_ALIASES: dict[str, list[str]] = {
    "Kaohsiung": ["Kaohsiung"],
    "Keelung": ["Keelung", "Jilong", "Chilung"],
    "Port Klang": ["Port Klang", "Klang", "Westports", "Northport"],
    "Cat Lai": ["Cat Lai", "Ho Chi Minh City", "Saigon"],
    "Manzanillo": ["Manzanillo"],
    "Yantian": ["Yantian", "Shenzhen"],
    "Busan": ["Busan", "Pusan"],
    "Laem Chabang": ["Laem Chabang"],
}
# On-route places for each lane: origin ports and country, transit straits and seas,
# transshipment hubs, destination ports and country. Lane signals (G3, L2) must name one of these
# in the quote's own search line. Country entries also match their COUNTRY_ALIASES.
_PACIFIC = ["Pacific", "transpacific", "trans-Pacific"]
_US_WEST_COAST = ["Los Angeles", "Long Beach", "Oakland", "Seattle", "Tacoma", "US West Coast",
                  "West Coast", "United States"]
_MALACCA = ["Singapore", "Singapore Strait", "Strait of Malacca", "Malacca Strait", "Malacca"]
_INDIA_EAST = ["Bay of Bengal", "Chennai", "Kattupalli", "Krishnapatnam", "Visakhapatnam"]
_INDIA_WEST = ["Colombo", "Arabian Sea", "Nhava Sheva", "JNPT", "Mumbai", "Mundra"]
LANE_ROUTES: dict[tuple[str, str], list[str]] = {
    ("Taiwan", "United States"): ["Kaohsiung", "Keelung", "Taiwan", "Bashi Channel", "Luzon Strait",
                                  *_PACIFIC, *_US_WEST_COAST],
    ("Taiwan", "India"): ["Keelung", "Kaohsiung", "Taiwan", "Taiwan Strait", "South China Sea", *_MALACCA,
                          *_INDIA_EAST, *_INDIA_WEST, "India"],
    ("Malaysia", "United States"): ["Port Klang", "Westports", "Northport", "Malaysia", *_MALACCA,
                                    "South China Sea", *_PACIFIC, *_US_WEST_COAST],
    ("Vietnam", "India"): ["Cat Lai", "Cai Mep", "Ho Chi Minh City", "Saigon", "Vietnam", "South China Sea",
                           *_MALACCA, "Port Klang", *_INDIA_EAST, *_INDIA_WEST, "India"],
    ("Mexico", "United States"): ["Manzanillo", "Mexico", "Nuevo Laredo", "Laredo", "US-Mexico border",
                                  "U.S.-Mexico border", "Texas", "Kansas City", "United States"],
    ("China", "United States"): ["Yantian", "Shenzhen", "China", "South China Sea", "Luzon Strait",
                                 "Bashi Channel", *_PACIFIC, *_US_WEST_COAST],
    ("South Korea", "India"): ["Busan", "South Korea", "Korea Strait", "East China Sea", "Taiwan Strait",
                               "South China Sea", *_MALACCA, "Port Klang", *_INDIA_EAST, *_INDIA_WEST, "India"],
    ("Thailand", "United States"): ["Laem Chabang", "Thailand", "Gulf of Thailand", "South China Sea",
                                    "Singapore", *_PACIFIC, *_US_WEST_COAST],
}

# --- Source tiers (hand-curated). A domain matches an entry or any subdomain of it. -------------
SOURCE_TIER_1_SUFFIXES = (".gov", ".int", ".go.kr", ".go.th", ".go.jp", ".gob.mx", ".nic.in", ".europa.eu")
SOURCE_TIER_1_INFIXES = (".gov.",)  # e.g. customs.gov.my, cbic.gov.in
SOURCE_TIER_1_DOMAINS = (
    "wto.org", "unctad.org", "un.org", "wcoomd.org", "imo.org", "europa.eu",
    "twport.com.tw", "busanpa.com", "laemchabangport.com", "puertomanzanillo.com.mx",
    "yict.com.cn", "saigonnewport.com.vn", "westportsholdings.com", "pka.gov.my",
)
SOURCE_TIER_2_DOMAINS = (
    "reuters.com", "bloomberg.com", "ft.com", "theguardian.com", "asia.nikkei.com", "nikkei.com",
    "lloydslist.com", "lloydslist.maritimeintelligence.informa.com", "joc.com", "splash247.com",
    "economictimes.indiatimes.com", "economictimes.com",
)


def tier_table():
    from engine.sources import TierTable
    return TierTable(SOURCE_TIER_1_SUFFIXES, SOURCE_TIER_1_INFIXES, SOURCE_TIER_1_DOMAINS,
                     SOURCE_TIER_2_DOMAINS)

# Paths
ROOT = Path(__file__).resolve().parent.parent
DATA_CSV = ROOT / "data" / "suppliers.csv"
RUNS_DIR = ROOT / "runs"
ENV_FILE = ROOT / ".env"
