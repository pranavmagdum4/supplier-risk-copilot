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
# Places actually on each lane (endpoints are added from COUNTRY_ALIASES and the origin ports).
_TRANSPACIFIC_US = ["Pacific", "transpacific", "trans-Pacific", "US West Coast", "West Coast",
                    "Los Angeles", "Long Beach", "Oakland", "Seattle", "Tacoma"]
_TO_INDIA = ["Bay of Bengal", "Indian Ocean", "Chennai", "Nhava Sheva", "JNPT", "Mumbai",
             "Visakhapatnam", "Kattupalli"]
LANE_PLACES: dict[tuple[str, str], list[str]] = {
    ("Taiwan", "United States"): ["Taiwan Strait", "Bashi Channel", *_TRANSPACIFIC_US],
    ("Taiwan", "India"): ["South China Sea", "Strait of Malacca", "Malacca", "Singapore Strait",
                          "Singapore", *_TO_INDIA],
    ("Malaysia", "United States"): ["Strait of Malacca", "Malacca", "South China Sea", *_TRANSPACIFIC_US],
    ("Vietnam", "India"): ["South China Sea", "Strait of Malacca", "Malacca", "Singapore Strait",
                           "Singapore", *_TO_INDIA],
    ("Mexico", "United States"): ["US-Mexico border", "U.S.-Mexico border", "Laredo", "Nuevo Laredo",
                                  "cross-border rail", "border crossing"],
    ("China", "United States"): ["South China Sea", "Luzon Strait", *_TRANSPACIFIC_US],
    ("South Korea", "India"): ["East China Sea", "Taiwan Strait", "South China Sea", "Strait of Malacca",
                               "Malacca", "Singapore Strait", "Singapore", *_TO_INDIA],
    ("Thailand", "United States"): ["Gulf of Thailand", "South China Sea", *_TRANSPACIFIC_US],
}

# --- Source tiers (hand-curated). A domain matches an entry or any subdomain of it. -------------
SOURCE_TIER_1_SUFFIXES = (".gov", ".int", ".go.kr", ".go.th", ".go.jp", ".gob.mx", ".nic.in", ".europa.eu")
SOURCE_TIER_1_INFIXES = (".gov.",)  # e.g. customs.gov.my, cbic.gov.in
SOURCE_TIER_1_DOMAINS = (
    "wto.org", "unctad.org", "wcoomd.org", "imo.org", "europa.eu",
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
