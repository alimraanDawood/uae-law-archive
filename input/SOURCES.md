# UAE legal sources: priority list

Edit the **Priority** column, then hand this file to the download session along with `HANDOFF.md`.
The session downloads P1 first, then P2, then P3, and skips anything marked `skip`.

Counts are unique archived PDFs found in the Wayback Machine on 2026-12-15. "Live" means the site itself opened from outside the UAE on that date (✔ = opens, ✖ = blocked or times out, ~ = partly, e.g. it rate-limits scripts).

## P1: primary legislation and official gazettes (suggested)

| Priority | Source | Jurisdiction | What it is | PDFs | EN | AR | Live |
|---|---|---|---|---|---|---|---|
| P1 | dlp.dubai.gov.ae | Dubai | Dubai Legislation Portal: laws, decrees, resolutions | 1,077 | 808 | 269 | ✖ |
| P1 | legal.dubai.gov.ae | Dubai | Government of Dubai Legal Affairs Department | 834 | 701 | 133 | ✖ |
| P1 | slc.dubai.gov.ae | Dubai | Supreme Legislation Committee (Official Gazette) | 74 | 14 | 60 | ✖ |
| P1 | uaelegislation.gov.ae | Federal | UAE federal legislation portal | 743 | 353 | 390 | ✖ (Cloudflare block) |
| P1 | moj.gov.ae | Federal | Ministry of Justice | 816 | 233 | 583 | ✔ |
| P1 | elaws.moj.gov.ae | Federal | Ministry of Justice e-laws | 28 | 23 | 5 | ✖ |

## P2: courts, regulators and free-zone law (suggested)

| Priority | Source | Jurisdiction | What it is | PDFs | EN | AR | Live |
|---|---|---|---|---|---|---|---|
| P2 | dubaicourts.gov.ae | Dubai | Dubai Courts | 250 | 231 | 19 | ✖ |
| P2 | dc.gov.ae | Dubai | Dubai Courts (current domain) | 104 | 76 | 28 | ✖ |
| P2 | adjd.gov.ae | Abu Dhabi | Abu Dhabi Judicial Department | 570 | 215 | 355 | ✔ |
| P2 | difccourts.ae | DIFC | DIFC Courts: judgments, rules, practice directions | 537 | 536 | 1 | ✔ |
| P2 | difc.com | DIFC | DIFC laws and regulations | 1,123 | 1,117 | 6 | ~ |
| P2 | difc.ae | DIFC | DIFC (older domain) | 1,787 | 1,763 | 24 | ✔ |
| P2 | dfsa.ae | DIFC | Dubai Financial Services Authority rulebook | 1,418 | 1,415 | 3 | ✔ |
| P2 | adgm.com | ADGM | Abu Dhabi Global Market legislation and courts | 3,313 | 2,863 | 445 | ✔ |
| P2 | dubailand.gov.ae | Dubai | Dubai Land Department: real estate law | 688 | 449 | 239 | ✔ |
| P2 | rera.gov.ae | Dubai | Real Estate Regulatory Agency | 3 | 3 | 0 | – |
| P2 | vara.ae | Dubai | Virtual Assets Regulatory Authority | 72 | 72 | 0 | ✔ |
| P2 | mohre.gov.ae | Federal | Ministry of Human Resources: labour law | 958 | 762 | 196 | ✖ |
| P2 | sca.gov.ae | Federal | Securities and Commodities Authority | 710 | 505 | 205 | ✔ |
| P2 | centralbank.ae | Federal | Central Bank of the UAE: circulars, regulations | 7,694 | 6,752 | 908 | ✔ |
| P2 | mof.gov.ae | Federal | Ministry of Finance: tax laws and treaties | 1,372 | 736 | 633 | ✔ |
| P2 | u.ae | Federal | UAE government portal | 1,962 | 1,526 | 434 | ✖ |

## P3: other government bodies (mixed: regulations, but also reports, brochures, forms)

| Priority | Source | Jurisdiction | What it is | PDFs | EN | AR |
|---|---|---|---|---|---|---|
| P3 | dm.gov.ae | Dubai | Dubai Municipality: building codes, local orders | 2,709 | 2,239 | 465 |
| P3 | dha.gov.ae | Dubai | Dubai Health Authority: health regulations | 2,505 | 2,314 | 191 |
| P3 | dubaided.gov.ae | Dubai | Dubai Economy: licensing, commercial rules | 1,556 | 1,511 | 45 |
| P3 | rta.ae | Dubai | Roads and Transport Authority | 1,447 | 1,391 | 56 |
| P3 | dewa.gov.ae | Dubai | Dubai Electricity and Water Authority | 1,499 | 1,349 | 149 |
| P3 | dubaipolice.gov.ae | Dubai | Dubai Police | 535 | 453 | 82 |
| P3 | shj.ae | Sharjah | Sharjah government | 1,377 | 1,170 | 207 |
| P3 | sharjah.ae | Sharjah | Sharjah government | 361 | 167 | 194 |
| P3 | rak.ae | Ras Al Khaimah | RAK government | 3,374 | 1,918 | 1,445 |
| P3 | ajman.ae | Ajman | Ajman government | 379 | 128 | 251 |
| P3 | abudhabi.gov.ae | Abu Dhabi | Abu Dhabi government | 363 | 152 | 211 |
| P3 | tamm.abudhabi | Abu Dhabi | Abu Dhabi services portal | 13 | 13 | 0 |
| skip? | khda.gov.ae | Dubai | Knowledge and Human Development Authority: mostly school inspection reports | 12,517 | 8,192 | 4,283 |

**Totals:** 54,768 PDFs. P1 has 3,572, P2 22,561, and P3 including KHDA 28,635.

## Not yet in the manifests (the download session should discover these)

| Priority | Source | Why it's not in the manifests yet | How to get it |
|---|---|---|---|
| P2 | tax.gov.ae (Federal Tax Authority) | The archive index timed out | Re-run the archive query. The site also opens live (✔) |
| P2 | en.adgm.thomsonreuters.com | Full ADGM legislation database (HTML) | Live site (✔) |
| P2 | dfsaen.thomsonreuters.com | Full DFSA rulebook (HTML) | Live site (✔) |
| P2 | rulebook.centralbank.ae | Central Bank rulebook (HTML) | Live site (✔) |
| P3 | wipo.int/wipolex (UAE profile) | Federal IP and commercial laws with English translations | Live site (✔) |
| P3 | constituteproject.org | UAE Constitution in English | Live site (✔) |
| P3 | ILO NATLEX, FAOLEX, Refworld | International databases with UAE laws | Live; they blocked scripted requests, so use a slow, polite fetch |
| P3 | jafza.ae, dafz.ae, rakez.com, dmcc.ae | Free-zone regulations | Live (✔) plus archive |
| P3 | sjd.gov.ae, ajmanlaw.ae | Sharjah Judicial Department, Ajman legal | Archive only (✖ live) |

Language tags are best-guesses from the URL: Arabic script or `/ar/` in the path means AR. A few AR documents with English filenames will be tagged EN until text extraction checks them (see HANDOFF.md, phase 4).
