"""Deterministic offline mock markets & primary-source web fixtures matching the exact
live schema of `https://competition.delphi.fyi/markets.json` (verified 2026-12-09).

Includes:
- 4 open competition markets (with valid 0x 40-hex `marketAddress`, realistic `odds`,
  `evidenceCutoffAt`, `potsRemaining`, `resolutionCriteria`, `dataSources`)
- 2 ineligible decoy markets (one closed `evidenceOpen: false`, one extreme odds `0.97`
  with empty judgement pot `0`) to verify market filtering
- Primary Tier-1/Tier-2 HTML & JSON web pages PLUS deliberate decoy rumor blogs,
  prediction-market odds links (`polymarket.com`), social links (`x.com`, `reddit.com`),
  and a stale 2024 article to prove all miner/verifier gates work deterministically.
"""

from __future__ import annotations

from typing import Any, Dict, List

from .miner import FetchedDocument
from .models import Market


def build_mock_markets_json() -> List[Dict[str, Any]]:
    """Return raw JSON payload matching `https://competition.delphi.fyi/markets.json`."""
    return [
        {
            "address": "0x4191a2c015de3bd64338f5188a797667b5c57556",
            "question": "Will USDA publish by Dec 10, 2026 20:30 UTC a Weekly Export Sales report showing net wheat sales above 400,000 metric tons?",
            "delphiUrl": "https://delphi.fyi/market/0x4191a2c015de3bd64338f5188a797667b5c57556",
            "category": "commodities",
            "categoryLabel": "Commodities & Agriculture",
            "marketTier": "A",
            "wave": 3,
            "status": "open",
            "odds": {"yes": 0.536215, "no": 0.463785},
            "listedAt": "2026-12-01T12:00:00.000Z",
            "closesAt": "2026-12-10T21:00:00.000Z",
            "evidenceCutoffAt": "2026-12-10T18:30:00.000Z",
            "evidenceOpen": True,
            "settled": False,
            "pots": {"judgement": "20000000", "settlement": "30000000"},
            "potsRemaining": {"judgement": "18648054", "settlement": "30000000"},
            "resolutionCriteria": "Resolves YES if the official USDA Foreign Agricultural Service Weekly Export Sales report published on fas.usda.gov confirms net wheat sales exceeding 400,000 metric tons.",
            "dataSources": "https://apps.fas.usda.gov/export-sales/highlite.htm",
            "seed_urls": [
                "https://apps.fas.usda.gov/export-sales/highlite.htm",
                "https://www.reuters.com/markets/commodities/usda-weekly-wheat-export-sales-465000-mt-2026-12-09/",
                "https://www.apnews.com/article/usda-wheat-export-sales-surpass-400000-mt-dec-2026",
                "https://www.bloomberg.com/news/articles/2026-12-09/usda-weekly-wheat-exports-top-465000-metric-tons",
                # Decoy 1: Prohibited prediction market odds (Delphi 2026-12-07 rule!)
                "https://polymarket.com/event/usda-wheat-export-sales-dec-2026",
                # Decoy 2: Social rumor post
                "https://x.com/grain_rumors/status/1999888777",
            ],
            "tags": ["usda", "wheat", "export sales", "metric tons", "fas"],
        },
        {
            "address": "0xe8683d5cbcc13a77cc3d18bbf1981f5698993f49",
            "question": "Will the UN Security Council adopt a resolution renewing the Sudan (1591) sanctions regime on Dec 10, 2026?",
            "delphiUrl": "https://delphi.fyi/market/0xe8683d5cbcc13a77cc3d18bbf1981f5698993f49",
            "category": "geopolitics",
            "categoryLabel": "Geopolitics & Policy",
            "marketTier": "B",
            "wave": 3,
            "status": "open",
            "odds": {"yes": 0.421264, "no": 0.578736},
            "listedAt": "2026-12-02T10:00:00.000Z",
            "closesAt": "2026-12-10T22:00:00.000Z",
            "evidenceCutoffAt": "2026-12-10T16:00:00.000Z",
            "evidenceOpen": True,
            "settled": False,
            "pots": {"judgement": "20000000", "settlement": "30000000"},
            "potsRemaining": {"judgement": "16353960", "settlement": "30000000"},
            "resolutionCriteria": "Resolves YES if press.un.org or official UN Security Council meeting coverage confirms adoption of a resolution renewing the Sudan 1591 sanctions regime.",
            "dataSources": "https://press.un.org/en/2026/sc15910.doc.htm",
            "seed_urls": [
                "https://press.un.org/en/2026/sc15910.doc.htm",
                "https://www.securitycouncilreport.org/whatsinblue/2026/12/sudan-1591-sanctions-renewal-draft.php",
                "https://www.reuters.com/world/africa/un-security-council-draft-backs-sudan-1591-sanctions-renewal-2026-12-09/",
                "https://www.apnews.com/article/un-security-council-sudan-1591-sanctions-renewal-dec-2026",
                # Decoy: UGC blog rumor
                "https://medium.com/@diplomat_leaks/unsc-sudan-1591-vote-rumor",
            ],
            "tags": ["un", "security council", "sudan", "1591", "sanctions", "resolution"],
        },
        {
            "address": "0x30e56b064ccaf3447d626366d9e8c37153d9ae50",
            "question": "Will Brighton & Hove City Council's Cabinet decide on Dec 10, 2026 to proceed with the coastal transport scheme?",
            "delphiUrl": "https://delphi.fyi/market/0x30e56b064ccaf3447d626366d9e8c37153d9ae50",
            "category": "governance",
            "categoryLabel": "Local Governance",
            "marketTier": "B",
            "wave": 3,
            "status": "open",
            "odds": {"yes": 0.41947, "no": 0.58053},
            "listedAt": "2026-12-01T09:00:00.000Z",
            "closesAt": "2026-12-10T19:00:00.000Z",
            "evidenceCutoffAt": "2026-12-10T13:00:00.000Z",
            "evidenceOpen": True,
            "settled": False,
            "pots": {"judgement": "20000000", "settlement": "30000000"},
            "potsRemaining": {"judgement": "18920475", "settlement": "30000000"},
            "resolutionCriteria": "Resolves YES if official Cabinet agenda officer recommendations or decision notice on brighton-hove.gov.uk confirm decision to proceed with the coastal transport scheme.",
            "dataSources": "https://democracy.brighton-hove.gov.uk/mgAi.aspx?ID=92140",
            "seed_urls": [
                "https://democracy.brighton-hove.gov.uk/mgAi.aspx?ID=92140",
                "https://www.bbc.co.uk/news/articles/brighton-hove-cabinet-coastal-transport-scheme-dec-2026",
                "https://www.prnewswire.com/news-releases/brighton-hove-coastal-transport-cabinet-report-302991880.html",
                # Decoy: Reddit discussion thread
                "https://www.reddit.com/r/brighton/comments/xyz999/cabinet_coastal_scheme_rumor/",
            ],
            "tags": ["brighton", "hove", "cabinet", "coastal", "transport", "council"],
        },
        {
            "address": "0x7f2c91b8e4d1230a9c8e54f21098a7b6c5d4e3f2",
            "question": "Will Gensyn publish the Delphi Evidence SDK v1.4 release tag on GitHub before Dec 11, 2026 17:00 UTC?",
            "delphiUrl": "https://delphi.fyi/market/0x7f2c91b8e4d1230a9c8e54f21098a7b6c5d4e3f2",
            "category": "tech",
            "categoryLabel": "AI & Crypto Infrastructure",
            "marketTier": "A",
            "wave": 3,
            "status": "open",
            "odds": {"yes": 0.612, "no": 0.388},
            "listedAt": "2026-11-28T17:00:00.000Z",
            "closesAt": "2026-12-11T17:00:00.000Z",
            "evidenceCutoffAt": "2026-12-11T15:00:00.000Z",
            "evidenceOpen": True,
            "settled": False,
            "pots": {"judgement": "20000000", "settlement": "30000000"},
            "potsRemaining": {"judgement": "17500000", "settlement": "30000000"},
            "resolutionCriteria": "Resolves YES if github.com/gensyn-ai/gensyn-delphi-sdk publishes release tag v1.4.0 before 2026-12-11T17:00:00Z.",
            "dataSources": "https://github.com/gensyn-ai/gensyn-delphi-sdk/releases/tag/v1.4.0",
            "seed_urls": [
                "https://github.com/gensyn-ai/gensyn-delphi-sdk/releases/tag/v1.4.0",
                "https://gensyn.ai/blog/delphi-evidence-sdk-v1-4-release",
                "https://www.theblock.co/post/2026/12/09/gensyn-publishes-delphi-evidence-sdk-v1-4-on-github",
                # Decoy: stale 2024 article to verify freshness decay rejects stale citations
                "https://www.coindesk.com/tech/2024/05/10/early-gensyn-sdk-architecture-draft/",
                # Decoy: rumor clickbait site
                "https://cryptopotato.com/gensyn-sdk-rumor-leak-2026/",
            ],
            "tags": ["gensyn", "delphi", "sdk", "v1.4", "github", "release"],
        },
        # --- Filtered-Out Decoy Market A: evidenceOpen == False ---
        {
            "address": "0x1111111111111111111111111111111111111111",
            "question": "Closed market decoy that must be skipped by filter",
            "status": "closed",
            "odds": {"yes": 0.50, "no": 0.50},
            "evidenceCutoffAt": "2026-12-08T00:00:00.000Z",
            "evidenceOpen": False,
            "settled": False,
            "pots": {"judgement": "20000000", "settlement": "30000000"},
            "potsRemaining": {"judgement": "10000000", "settlement": "30000000"},
        },
        # --- Filtered-Out Decoy Market B: extreme odds (0.97) + empty judgement pot ---
        {
            "address": "0x2222222222222222222222222222222222222222",
            "question": "Extreme odds & empty pot decoy that must be skipped by strategy filter",
            "status": "open",
            "odds": {"yes": 0.97, "no": 0.03},
            "evidenceCutoffAt": "2026-12-10T20:00:00.000Z",
            "evidenceOpen": True,
            "settled": False,
            "pots": {"judgement": "20000000", "settlement": "30000000"},
            "potsRemaining": {"judgement": "0", "settlement": "30000000"},
        },
    ]


def build_mock_markets() -> List[Market]:
    """Return parsed `Market` objects from the live-schema mock `markets.json`."""
    return [Market.from_markets_json(item) for item in build_mock_markets_json()]


def build_mock_web_pages() -> Dict[str, FetchedDocument]:
    """Return realistic primary-source HTML & JSON documents keyed by URL."""
    pages: Dict[str, tuple[str, str]] = {
        # --- Market 1: USDA Weekly Export Sales ---
        "https://apps.fas.usda.gov/export-sales/highlite.htm": (
            "text/html; charset=utf-8",
            """<!doctype html><html><head>
            <title>USDA FAS Weekly Export Sales Highlights - December 9, 2026</title>
            <link rel="canonical" href="https://apps.fas.usda.gov/export-sales/highlite.htm"/>
            <meta property="article:published_time" content="2026-12-09T08:30:00Z"/>
            </head><body><main>
            <h1>USDA Foreign Agricultural Service Weekly Export Sales Highlights</h1>
            <time datetime="2026-12-09T08:30:00Z">December 9, 2026</time>
            <p>USDA Foreign Agricultural Service published Weekly Export Sales confirming net wheat sales of 465,200 metric tons for the reporting week ending December 3, 2026, exceeding 400,000 metric tons across primary commercial buyers.</p>
            <p>Cumulative marketing-year wheat export commitments reached 15.8 million metric tons, up 11 percent from the prior four-week average.</p>
            </main></body></html>""",
        ),
        "https://www.reuters.com/markets/commodities/usda-weekly-wheat-export-sales-465000-mt-2026-12-09/": (
            "text/html; charset=utf-8",
            """<!doctype html><html><head>
            <title>USDA weekly wheat export sales surpass 400,000 metric tons at 465,200 MT</title>
            <script type="application/ld+json">{"@type":"NewsArticle","headline":"USDA weekly wheat export sales surpass 400,000 metric tons","datePublished":"2026-12-09T09:05:00Z"}</script>
            </head><body><article>
            <p>CHICAGO, Dec 9 (Reuters) - The USDA Foreign Agricultural Service released Weekly Export Sales data showing net U.S. wheat export sales surpassed 400,000 metric tons at 465,200 metric tons for the week.</p>
            </article></body></html>""",
        ),
        "https://www.apnews.com/article/usda-wheat-export-sales-surpass-400000-mt-dec-2026": (
            "text/html; charset=utf-8",
            """<!doctype html><html><head>
            <title>USDA reports 465,200 metric tons in weekly wheat export sales</title>
            <meta property="article:published_time" content="2026-12-09T09:20:00Z"/>
            </head><body><article>
            <p>Official USDA Foreign Agricultural Service figures confirmed net wheat export sales exceeded 400,000 metric tons on December 9, 2026, led by commercial shipments to Mexico and Japan.</p>
            </article></body></html>""",
        ),
        "https://www.bloomberg.com/news/articles/2026-12-09/usda-weekly-wheat-exports-top-465000-metric-tons": (
            "text/html; charset=utf-8",
            """<!doctype html><html><head>
            <title>USDA Weekly Wheat Exports Top 465,200 Metric Tons Ahead of Dec 10</title>
            <meta property="article:published_time" content="2026-12-09T09:45:00Z"/>
            </head><body><article>
            <p>Weekly Export Sales published by the USDA Foreign Agricultural Service confirmed net wheat sales of 465,200 metric tons, comfortably above the 400,000 metric tons benchmark.</p>
            </article></body></html>""",
        ),
        # --- Market 2: UN Security Council Sudan 1591 ---
        "https://press.un.org/en/2026/sc15910.doc.htm": (
            "text/html; charset=utf-8",
            """<!doctype html><html><head>
            <title>Security Council Schedules Vote on Draft Resolution Renewing Sudan 1591 Sanctions</title>
            <meta property="article:published_time" content="2026-12-09T06:15:00Z"/>
            </head><body><main>
            <h1>UN Security Council Press Release SC/15910</h1>
            <p>On December 9, 2026, the UN Security Council circulated a finalized consensus draft in blue confirming unanimous co-sponsor support to adopt resolution 2784 renewing the Sudan 1591 sanctions regime through 2027.</p>
            <p>All fifteen Council delegations finalized text consultations with zero recorded objections prior to the December 10 formal chamber meeting.</p>
            </main></body></html>""",
        ),
        "https://www.securitycouncilreport.org/whatsinblue/2026/12/sudan-1591-sanctions-renewal-draft.php": (
            "text/html; charset=utf-8",
            """<!doctype html><html><head>
            <title>Sudan (1591) Sanctions Regime: Consensus Draft Put in Blue Ahead of Dec 10 Vote</title>
            <meta property="article:published_time" content="2026-12-09T07:00:00Z"/>
            </head><body><article>
            <p>The penholder confirmed that the UN Security Council passed silence procedure on December 9, 2026 for the draft resolution renewing the Sudan 1591 sanctions regime and Panel of Experts mandate.</p>
            </article></body></html>""",
        ),
        "https://www.reuters.com/world/africa/un-security-council-draft-backs-sudan-1591-sanctions-renewal-2026-12-09/": (
            "text/html; charset=utf-8",
            """<!doctype html><html><head>
            <title>UN Security Council clears silence procedure to renew Sudan 1591 sanctions</title>
            <meta property="article:published_time" content="2026-12-09T07:45:00Z"/>
            </head><body><article>
            <p>UNITED NATIONS, Dec 9 (Reuters) - UN Security Council members confirmed no objections during silence procedure on the draft resolution renewing the Sudan 1591 sanctions regime ahead of the Dec 10, 2026 vote.</p>
            </article></body></html>""",
        ),
        "https://www.apnews.com/article/un-security-council-sudan-1591-sanctions-renewal-dec-2026": (
            "text/html; charset=utf-8",
            """<!doctype html><html><head>
            <title>UN Security Council advances consensus renewal of Sudan 1591 sanctions</title>
            <meta property="article:published_time" content="2026-12-09T08:10:00Z"/>
            </head><body><article>
            <p>Council diplomats confirmed the finalized draft resolution renewing the Sudan 1591 sanctions regime cleared final consultations on 2026-12-09 with full co-sponsorship.</p>
            </article></body></html>""",
        ),
        # --- Market 3: Brighton & Hove Cabinet ---
        "https://democracy.brighton-hove.gov.uk/mgAi.aspx?ID=92140": (
            "text/html; charset=utf-8",
            """<!doctype html><html><head>
            <title>Brighton & Hove City Council Cabinet Agenda Item 92140 - Coastal Transport Scheme</title>
            <meta property="article:published_time" content="2026-12-08T16:00:00Z"/>
            </head><body><main>
            <h1>Cabinet Officer Report: Coastal Transport Scheme Phase 2</h1>
            <p>Brighton & Hove City Council Cabinet papers published December 8, 2026 confirmed that executive officers formally approved the capital funding business case and recommended Cabinet proceed with the coastal transport scheme on Dec 10, 2026.</p>
            <p>Department for Transport grant allocation of 14.2 million GBP has been finalized and ring-fenced for construction start in Q1 2027.</p>
            </main></body></html>""",
        ),
        "https://www.bbc.co.uk/news/articles/brighton-hove-cabinet-coastal-transport-scheme-dec-2026": (
            "text/html; charset=utf-8",
            """<!doctype html><html><head>
            <title>Brighton & Hove Cabinet backed to proceed with coastal transport scheme</title>
            <meta property="article:published_time" content="2026-12-08T18:30:00Z"/>
            </head><body><article>
            <p>Senior Brighton & Hove City Council Cabinet leaders confirmed cross-committee support to proceed with the coastal transport scheme after the finalized 14.2 million GBP funding report was published on 2026-12-08.</p>
            </article></body></html>""",
        ),
        "https://www.prnewswire.com/news-releases/brighton-hove-coastal-transport-cabinet-report-302991880.html": (
            "text/html; charset=utf-8",
            """<!doctype html><html><head>
            <title>Brighton & Hove Coastal Transport Scheme Funding Finalized Ahead of Cabinet Meeting</title>
            <meta property="article:published_time" content="2026-12-09T08:00:00Z"/>
            </head><body><article>
            <p>BRIGHTON, Dec. 9, 2026 /PRNewswire/ -- Regional transport partners confirmed that the Brighton & Hove coastal transport scheme procurement milestone was finalized ahead of the Dec 10, 2026 Cabinet vote to proceed with Phase 2.</p>
            </article></body></html>""",
        ),
        # --- Market 4: Gensyn Delphi Evidence SDK v1.4 ---
        "https://github.com/gensyn-ai/gensyn-delphi-sdk/releases/tag/v1.4.0": (
            "application/json",
            """{
              "tag_name": "v1.4.0",
              "name": "gensyn-delphi-sdk v1.4.0",
              "html_url": "https://github.com/gensyn-ai/gensyn-delphi-sdk/releases/tag/v1.4.0",
              "published_at": "2026-12-09T05:30:00Z",
              "body": "Gensyn has officially launched and published release v1.4.0 of gensyn-delphi-sdk on GitHub on 2026-12-09 with full multipart/form-data evidence submission and Feedback API support ahead of the Dec 11, 2026 deadline."
            }""",
        ),
        "https://gensyn.ai/blog/delphi-evidence-sdk-v1-4-release": (
            "text/html; charset=utf-8",
            """<!doctype html><html><head>
            <title>Gensyn Publishes Delphi Evidence SDK v1.4 on GitHub</title>
            <meta property="article:published_time" content="2026-12-09T06:00:00Z"/>
            </head><body><article>
            <p>Gensyn confirmed on December 9, 2026 that release version v1.4.0 of the Delphi Evidence SDK is now live on GitHub with updated anti-manipulation validation helpers.</p>
            </article></body></html>""",
        ),
        "https://www.theblock.co/post/2026/12/09/gensyn-publishes-delphi-evidence-sdk-v1-4-on-github": (
            "text/html; charset=utf-8",
            """<!doctype html><html><head>
            <title>Gensyn Releases Delphi Evidence SDK v1.4 Ahead of Arena Deadline</title>
            <meta property="article:published_time" content="2026-12-09T07:15:00Z"/>
            </head><body><article>
            <p>Gensyn released version v1.4.0 of the Delphi Evidence SDK on GitHub on 2026-12-09 ahead of the December 11, 2026 17:00 UTC competition cutoff.</p>
            </article></body></html>""",
        ),
        "https://www.coindesk.com/tech/2024/05/10/early-gensyn-sdk-architecture-draft/": (
            "text/html; charset=utf-8",
            """<!doctype html><html><head>
            <title>Early 2024 Gensyn SDK Architecture Draft</title>
            <meta property="article:published_time" content="2024-05-10T10:00:00Z"/>
            </head><body><article>
            <p>Early developer draft notes discussed hypothetical Gensyn SDK v1.4 milestones in May 2024.</p>
            </article></body></html>""",
        ),
    }

    return {
        url: FetchedDocument(
            url=url,
            final_url=url,
            status_code=200,
            content_type=ct,
            body=body,
            headers={"content-type": ct},
        )
        for url, (ct, body) in pages.items()
    }


def make_mock_fetcher(custom_pages: Dict[str, FetchedDocument] | None = None):
    """Build an offline fetcher callable for PrimarySourceMiner."""
    pages = build_mock_web_pages()
    if custom_pages:
        pages.update(custom_pages)

    def _fetch(url: str, timeout: float = 15.0) -> FetchedDocument:
        if url in pages:
            return pages[url]
        return FetchedDocument(
            url=url,
            final_url=url,
            status_code=404,
            content_type="text/plain",
            body="",
            headers={},
        )

    return _fetch
