<!-- agent-hint: Backed by evidencia/sources/ (CATALOG, RemoteSource, MediaWiki, Wikidata, DicionarioAberto, ArquivoPt, GovPt, GeoApiPt, Ipma, DadosGov, Vies, Gleif, DnsPt, Dgeg, CarrisMetropolitana, Rss, RtpNoticias, Ckan, CascaisDados, AguedaDados, PortoDados, Opendatasoft, SnsTransparencia, Iefp, Gtfs, FEEDS and feed in sources/gtfs.py, tails, valid_nif, build_sources and its CloudflareSession from unblock_requests) and Evidencia.targets/_search in evidencia/pipeline.py. Licence and terms statements were read from each service (probe captures in knowledge/wiki/audits/kev-rag/probes/); never soften the Arquivo.pt non-commercial terms. gov.pt, geoapi.pt, ipma, dados.gov.pt, vies, dns.pt, dgeg, carris-metropolitana, rtp-noticias, the four municipal and SNS catalogues and iefp have commercial = False because no reuse licence for them was read, not because a licence forbids it; keep that wording. The GLEIF CC0 statement is from https://www.gleif.org/en/meta/lei-data-terms-of-use. The gov.pt search is the portal's own front-end endpoint with no published contract; the live captures are in knowledge/wiki/audits/kev-rag/evidencia/live-gov/ and wave3/. The IEFP search is the job search page of iefponline.iefp.pt, read as HTML in ISO-8859-1; it has no published contract either. The source table must match CATALOG; the GTFS operators share one row there and have their own table. GTFS licences: CC BY for Metro de Lisboa (dados.gov.pt says cc-by; metrolisboa.pt/dados-abertos says 'Mais se informa que a licença utilizada é a CC4.0.'), CC0 for STCP (dadosabertos.cm-porto.pt); the others name none, TCB included (its open data page describes CC BY 4.0 in general terms and names no licence for the feed). Question parsing is in sources/gtfs_question.py: a question that the source cannot honour (day, time, destination, line) gets a passage that says so or no passage. -->

# Public sources

evidencia can search public services at question time, next to your own collections or instead of them. Some are open knowledge bases. The others give data about Portuguese public services, places, companies, domains, weather, the sea, earthquakes, fuel prices, buses, transport timetables, job offers, news and open datasets. Their passages go through the same gates as your documents. Each passage keeps a link to the page that it came from.

No source needs an API key.

## The sources

| Name | Service | Gives | Licence | Commercial use |
| --- | --- | --- | --- | --- |
| `pt.wikipedia` | [Wikipédia em português](https://pt.wikipedia.org) | Encyclopedia articles | CC BY-SA 4.0 | Yes, with attribution and share-alike |
| `pt.wikisource` | [Wikisource em português](https://pt.wikisource.org) | Public-domain texts: literature, laws, historical documents | CC BY-SA 4.0 | Yes, with attribution and share-alike |
| `pt.wiktionary` | [Wikcionário](https://pt.wiktionary.org) | Dictionary entries | CC BY-SA 4.0 | Yes, with attribution and share-alike |
| `wikidata` | [Wikidata](https://www.wikidata.org) | Short facts about people, places and things | CC0 1.0 | Yes |
| `dicionario-aberto` | [Dicionário Aberto](https://dicionario-aberto.net) | Word definitions | CC BY-SA 2.5 PT | Yes, with attribution and share-alike |
| `arquivo.pt` | [Arquivo.pt](https://arquivo.pt) | Archived Portuguese web pages since 1996 | Arquivo.pt terms of use | **No**. Research and education only |
| `gov.pt` | [gov.pt](https://www.gov.pt) | Public services for citizens and companies, practical guides, news, public bodies, and service desks with address and opening hours | gov.pt terms of use | Not cleared. No reuse licence is stated |
| `geoapi.pt` | [GEO API PT](https://geoapi.pt) | Municipalities: district, area, Censos 2011 and 2021, town hall contacts, parishes. Postal codes | Data from DGT (CAOP), INE (Censos) and CTT (postal codes) | Not cleared |
| `ipma` | [IPMA](https://www.ipma.pt) | Five-day weather forecasts and weather warnings for the district capitals and the islands. The earthquakes of the last 30 days, the sea state on the coast, and the UV index | IPMA open data terms | Not cleared. IPMA asks each user to send an email to webmaster@ipma.pt that names the use |
| `dados.gov.pt` | [dados.gov.pt](https://dados.gov.pt) | Open datasets of public bodies: what each holds, its publisher, licence and formats | Each dataset has its own licence | Not cleared for the catalogue. Each passage names the licence of its dataset |
| `vies` | [VIES](https://ec.europa.eu/taxation_customs/vies/) | The name and address registered for a Portuguese NIF or NIPC | European Commission VIES terms | Not cleared |
| `gleif` | [GLEIF](https://www.gleif.org) | Portuguese companies and other legal entities with an LEI: legal name, registered address, NIPC, date of creation, status | CC0 1.0 | Yes |
| `dns.pt` | [DNS.pt](https://www.dns.pt) | The holder, dates and name servers of a .pt domain | DNS.pt WHOIS terms | Not cleared |
| `dgeg` | [DGEG - Preços dos Combustíveis](https://precoscombustiveis.dgeg.gov.pt) | Pump prices at the filling stations of a mainland municipality or district, cheapest first | DGEG terms | Not cleared |
| `carris-metropolitana` | [Carris Metropolitana](https://carrismetropolitana.pt) | Bus lines of the Lisbon metropolitan area outside the city of Lisbon: the route, the municipalities and localities that each line serves, and its service alerts | Carris Metropolitana open data. No reuse licence is named | Not cleared |
| `rtp-noticias` | [RTP Notícias](https://www.rtp.pt/noticias) | The latest news headlines of the public broadcaster, with section, time and link | RTP terms | Not cleared. evidencia uses the headline and the link only, not the article text |
| `dadosabertos.cascais.pt` | [Dados Abertos Cascais](https://dadosabertos.cascais.pt) | Open datasets of the municipality of Cascais | Each dataset has its own licence | Not cleared for the catalogue. Each passage names the licence of its dataset |
| `dadosabertos.cm-agueda.pt` | [Dados Abertos Águeda](https://dadosabertos.cm-agueda.pt) | Open datasets of the municipality of Águeda | Each dataset has its own licence | Not cleared for the catalogue. Each passage names the licence of its dataset |
| `dadosabertos.cm-porto.pt` | [Dados Abertos Porto](https://dadosabertos.cm-porto.pt) | Open datasets of the municipality of Porto | Each dataset has its own licence | Not cleared for the catalogue. Each passage names the licence of its dataset |
| `transparencia.sns.gov.pt` | [SNS Transparência](https://transparencia.sns.gov.pt) | Datasets of the national health service, such as emergency visits or waiting times, with their publisher and number of records | Each dataset has its own licence | Not cleared for the catalogue. Each passage names the licence of its dataset |
| `iefp` | [IEFP - Ofertas de emprego](https://iefponline.iefp.pt) | Job offers of the public employment service: the job, the municipality, the schedule, the contract and the required education | IEFP terms | Not cleared. No reuse licence is stated |
| `cp`, `metro-lisboa` and other operators | [Timetables (GTFS)](#timetables-gtfs) | Scheduled departures, lines and stops of Portuguese transport operators | Per operator | Only the operators with a Creative Commons licence |

`GET /v1/sources` returns this table, with a field that says which sources the service has enabled.

Things to know about each source:

- **pt.wikipedia** mixes European and Brazilian Portuguese. Each article keeps the spelling of its first authors.
- **wikidata** gives facts, not prose. evidencia writes each fact as a line such as `Portugal, capital: Lisboa.`. The preferred value of a property comes first, and a deprecated value is left out. Labels are in Portuguese, or in the `mul` label that all languages share, such as the name of a person. An item or a value with neither adds nothing.
- **dicionario-aberto** is based on an old dictionary, so its spelling is from before the 1990 spelling reform. Use it for questions about the meaning of a word.
- **arquivo.pt** gives the text of whole pages, including menus and other page furniture. The select gate drops most of that text. evidencia reads the page text only from addresses on arquivo.pt.
- **gov.pt** gives the short description of each service, guide or news item that the portal search finds. It does not give the full page. For a service desk, such as an IEFP employment centre or a Loja do Cidadão, it gives the address and the opening hours. For a public body, such as a Câmara Municipal, it gives the area, the district and the web site. A news item has its publication date in its title, because news text often says "hoje" or "este ano". evidencia uses the search of the portal web page. The portal publishes no contract for it, so it can change without notice.
- **geoapi.pt** answers only for a municipality, a parish or a postal code in the question, such as `Évora`, `Junta de Freguesia de Canaviais` or `1000-001`. For a municipality, it gives the district, the area, the Censos 2011 and 2021 counts, the town hall contacts and the parishes. For a parish, it gives the municipality, the area, the Censos 2021 count and the contacts of the parish council. A parish name that several municipalities have adds nothing. evidencia writes each fact as a sentence, such as `Nos Censos de 2021, o município de Évora tinha 53 577 habitantes`. A name that is not a place adds nothing.
- **ipma** answers only for the 35 places that IPMA forecasts: the district capitals, the islands and some other towns. Each day of the forecast is one passage. The passage says "hoje", "amanhã" or "depois de amanhã" from the date of the server. The warnings passage names only yellow, orange and red warnings, or says that there are none. A question about earthquakes (sismo, terramoto, abalo) gets the count and the largest quake of the last 30 days, and then up to 20 quakes: those that people felt, those of magnitude 2.5 or more, and those in a region that holds a place name of the question as a whole word. A quake that IPMA gives no magnitude is left out. A question that names the Azores, Madeira or the mainland gets the areas that it names, and other questions get both areas. A question about the sea (mar, ondas, ondulação, agitação marítima, surf, but not "ondas de calor") gets the wave height, period and direction, the total sea height and the water temperature for the coast places that it names, one passage for each of 3 days. A question about the UV index gets its value and its risk level for the named places. The risk level uses the index rounded half up to a whole number, as the WHO bands do.
- **dados.gov.pt** tells where data is, not what the data says. Use it for questions such as "Há dados abertos sobre a qualidade do ar?".
- **vies** answers only for a NIF or NIPC in the question with a correct check digit, and only when the question names a tax number: NIF, NIPC, contribuinte, número fiscal, pessoa coletiva, IVA, or a number written as `PT500697256`. A phone number also has 9 digits, so a number alone is not read as a NIF. VIES knows only numbers registered for VAT. For a sole trader, the name is a person's name.
- **gleif** searches the names in the question, and a NIPC in a question that names a tax number, as for vies. When a whole name finds no entity, it searches the end of the name: "NIPC da EDP" finds EDP. It knows only entities that have an LEI: most large companies, banks, funds and many public bodies, but few small companies.
- **dns.pt** asks the .pt WHOIS server over TCP port 43, not over HTTP. It reads the registered domain of a host: `www.sapo.pt` is `sapo.pt`, and `loja.empresa.com.pt` is `empresa.com.pt`. The holder of a domain can be a private person.
- **dgeg** answers only when the question names a fuel and a mainland municipality or district, such as "Onde está o gasóleo mais barato em Évora?". "gasóleo" means Gasóleo simples, "gasolina" means Gasolina simples 95, and "GPL" means GPL Auto, unless the question names the full type. A district shares its name with a municipality, so "Lisboa" means the municipality, and "distrito de Lisboa" means the district. The first passage names the cheapest station. DGEG has no prices for Madeira and the Azores.
- **carris-metropolitana** answers only a question about buses: linha, autocarro, carreira, Carris or paragem, but not "carreira de tiro" or "linha de costa". A 4-digit line number, such as "Há perturbações na linha 3210?", gives the route of the line, the places that it serves and its alerts. A number from 1900 to 2099 is a line only after the word linha, carreira or autocarro, because "em 2026" is a year. The first part of a postal code, such as 2900 in 2900-461, is never a line. A place, such as "Que autocarros passam em Alhos Vedros?", gives the lines that serve it, up to 60. A municipality comes before a locality with the same name. An alert stays in the passages until its period ends, so a passage can name a planned change. The city of Lisbon has its own bus company, Carris, which this source does not cover.
- **rtp-noticias** reads the RSS feed of RTP Notícias. Each headline is one passage, with its section and its time in Lisbon. The retrieval ranks the headlines against the question. A headline is not the article, so an answer from it is short.
- **dadosabertos.cascais.pt**, **dadosabertos.cm-agueda.pt**, **dadosabertos.cm-porto.pt** and **transparencia.sns.gov.pt** are catalogues, as dados.gov.pt is. They tell where data is, not what the data says. SNS Transparência also gives the number of records of each dataset. The free-text search of the Porto portal finds no dataset, so evidencia searches each word of the question in the title and the description of each Porto dataset.
- **iefp** answers only a question about job offers: oferta de emprego or de trabalho, vaga de, vaga para, procuro trabalho, emprego or IEFP. "Vaga de calor", "vagas de estacionamento", "vagas para o curso", "centro de emprego" and "taxa de emprego" are not about jobs. The word "trabalho" alone is not enough, because "Código do Trabalho" is a law. It searches the job in the question in the municipality that the question names, such as "Há ofertas de emprego para cozinheiro em Sintra?". The first passage gives the number of offers that the IEFP search finds, or says that it finds none. The search finds an offer that has any of the words, so the passage gives the words of the search, as in `A pesquisa do IEFP por "cozinheiro" encontra 4 ofertas de emprego no município de Sintra.` A word that has no form in ISO-8859-1, the character set of the IEFP site, is left out of the search. Each offer after it is one passage with its number and a link to it. A question that names no job, such as "Há vagas de emprego em Évora?", gives the offers of the municipality. A question with neither a job nor a municipality adds nothing. The IEFP site publishes no contract for this search, so it can change without notice.

## Turn sources on

The service queries only the sources that its configuration names:

```toml
sources = ["pt.wikipedia", "wikidata", "dicionario-aberto"]
```

Or with the environment: `EVIDENCIA_SOURCES=pt.wikipedia,wikidata`.

Wikimedia asks every client to send a User-Agent with contact information. Set yours:

```toml
user_agent = "evidencia (https://your-site.example; you@example.org)"
```

Without contact information, Wikimedia can limit or block the requests.

## Ask a source

Name the sources in the request. A request can name a collection, sources, or both:

```bash
curl -s localhost:8080/v1/answer -H 'content-type: application/json' \
  -d '{"question": "Qual é a capital de Portugal?", "sources": ["pt.wikipedia", "wikidata"]}'
```

A request that names a source the service has not enabled returns 422. The default is no sources, so a request without `sources` searches only its collection.

Each passage in the response says where it came from:

| Field | Meaning |
| --- | --- |
| `origin` | The collection or the source that returned the passage |
| `source` | The document: a file name, or the page title for a remote source |
| `url` | The page to cite. Empty for documents added over HTTP |

## How a source is searched

1. evidencia finds the names in the question: runs of capitalised words, such as "Torre de Belém". A capitalised name without accents takes the spelling of the place: "Evora" is Évora. When the question has no capitalised word after its first word, as speech-to-text writes it, evidencia also finds the municipalities, districts, islands and IPMA places in it: "quantos habitantes tem evora" names Évora. An acronym such as INE does not count as a capitalised word. A capitalised question word, such as "Quando", is dropped only at the start of a sentence, so "São" in "Onde fica São João da Madeira?" stays part of the name. A place name that starts with such a word, such as São Pedro do Sul, keeps it also at the start of a sentence. A question with capitalised words names its places with capitals, so "Qual é o maior porto de Portugal?" names only Portugal. Some place names are also common words or person names, such as Tomar, Nelas, Caminha or Maia. evidencia never finds those in a question without capitals. Other names, such as Porto and Faro, are found in such a question, also when it means the common word. The list of places is `evidencia/locale/pt-places.json`, and `scripts/build_places.py` builds it again from geoapi.pt and IPMA. For the wikis, it fetches the page with that title first. Wikcionário also looks up the content words of the question as entries, up to two titles, so "O que significa saudade?" fetches the entry `saudade`. It skips the words that a question uses to ask about a word, such as "palavra" or "pronuncia". A keyword search has at most 300 characters, because Wikipédia refuses a longer one. For Wikidata, it fetches the item of the Wikipédia article with that title. For geoapi.pt, IPMA and DGEG, a name can also be the end of a longer name: "Câmara Municipal de Vila Nova de Gaia" finds the municipality Vila Nova de Gaia. GLEIF searches the end of a name only when the whole name finds nothing.
2. evidencia removes the question words and other common words from the question, and sends the rest as a keyword search. "Qual é a capital de Portugal?" becomes `capital portugal`. A keyword search finds only pages that contain every word, so the named page can be missing from it. For gov.pt, evidencia also searches each run of adjacent words, longest first, up to 6 searches, because a question often holds a word that no page has: "Como peço o subsídio de desemprego?" searches `peço subsídio desemprego`, `peço subsídio`, `subsídio desemprego`, `peço`, `subsídio` and `desemprego`.
3. The source returns a fixed number of documents: 4 pages for the wikis, Wikidata and Arquivo.pt; the entries for up to 3 words of the question for Dicionário Aberto; up to 6 results for each gov.pt search; 5 datasets for dados.gov.pt; up to 3 places or postal codes for geoapi.pt; up to 2 places for IPMA; up to 3 numbers for VIES; up to 4 entities for each GLEIF search; up to 2 domains for DNS.pt; the 3 cheapest stations for DGEG, with one more passage that names the cheapest; up to 3 lines or places for Carris Metropolitana; every headline in the RTP feed; 5 datasets for each municipal or SNS catalogue; and the first page of IEFP offers, up to 10, with one more passage that gives their number.
4. evidencia splits the documents into passages and ranks the passages with the same retrieval as a local collection. It drops a passage that repeats the text of a passage ranked above it.
5. The best passages from each source go to the select gate, interleaved by rank with the passages from the collection. The scores of different sources are not compared.

A wider round asks for more passages from the same documents, so it does not search the service again. evidencia keeps the documents for each question for 10 minutes. Two requests for the same question at the same time share one search.

Some sources read a reference list before they answer, such as the bus lines of Carris Metropolitana, the IPMA places or the DGEG fuels. evidencia keeps each list for one day, then reads it again. When that read fails, the source answers from the list it has, and tries again after 60 seconds. The failure shows in the source health of `GET /v1/sources`. A news feed changes during the day: evidencia reads the RTP feed at most once in 5 minutes, and every question in that time uses the same read. The documents for one RTP question are kept for 5 minutes. When the feed cannot be read, the source fails, and evidencia does not answer from old news.

## Sites that refuse a client

evidencia sends each request to a public source with the TLS handshake of a browser (curl_cffi), so a site that refuses plain scripts still answers. A site behind a Cloudflare challenge needs a browser to solve it. Run [FlareSolverr](https://github.com/FlareSolverr/FlareSolverr) and give its address:

```toml
flaresolverr_url = "http://127.0.0.1:8191"
```

With `flaresolverr_url`, evidencia sends a GET that a site refuses again through FlareSolverr. A request that the site answers stays fast, because it does not go through the browser. A solve can take up to `source_timeout` seconds. FlareSolverr solves only GET requests. A source that searches with a POST, such as gov.pt, does not go through it.

`transport` changes how every request is sent:

| `transport` | Sends each request |
| --- | --- |
| not set | With curl_cffi, and through FlareSolverr when a site refuses a GET and `flaresolverr_url` is set |
| `curl_cffi` | The same as not set |
| `requests` | With the plain `requests` library |
| `flaresolverr` | Each GET through FlareSolverr. Slow: use it only when every source needs it |
| `browserless` | Each GET through the [browserless](https://www.browserless.io) server at `browserless_url`. Other requests use `requests` |

A challenge page is the choice of the site. Read the terms of a site before you send solved requests to it, most of all in a product.

evidencia never answers from an archived copy of a page, because a passage must give the current text of the source. A challenge that no solver passes makes the source fail, as in the next section.

## Timetables (GTFS)

A GTFS source reads the timetable that a transport operator publishes as a static GTFS zip. It answers:

- the next departures from a stop, also to a destination: "Quando é o próximo comboio de Santa Apolónia para o Porto?", "de Faro a Tavira"
- the lines that serve a stop: "Que linhas passam no Marquês de Pombal?"
- the stops of a line: "Quais são as paragens da linha 728?"
- the first and last service of a line or a stop, also to a destination. Eight directions are described; with more, one passage gives the first and last service of all of them
- whether a line or an operator runs today: "A linha verde funciona hoje?"

**The times are scheduled times.** Each passage says "horário programado". evidencia does not read GTFS-Realtime, so a delay, a cancellation or a strike does not show.

### Operators

| Name | Operator | Licence | Attribution | Zip cap |
| --- | --- | --- | --- | --- |
| `cp` | [CP](https://www.cp.pt) trains | None named | Comboios de Portugal | 8 MB |
| `metro-lisboa` | [Metro de Lisboa](https://www.metrolisboa.pt) | CC BY | Metropolitano de Lisboa | 8 MB |
| `carris` | [Carris](https://www.carris.pt), Lisbon city | None named | Carris | 100 MB |
| `carris-metropolitana` | [Carris Metropolitana](https://carrismetropolitana.pt): served by [that source](#the-sources), from its API, with lines and alerts and no times | No GTFS | | |
| `stcp` | [STCP](https://www.stcp.pt), Porto buses | CC0 1.0 | STCP | 20 MB |
| `metro-porto` | [Metro do Porto](https://www.metrodoporto.pt) | None named | Metro do Porto | 8 MB |
| `fertagus` | [Fertagus](https://www.fertagus.pt) trains | None named | Fertagus | 8 MB |
| `mts` | [Metro Transportes do Sul](https://www.mts.pt) | None named | Metro Transportes do Sul | 8 MB |
| `ttsl` | [Transtejo Soflusa](https://ttsl.pt) boats | None named | Transtejo Soflusa | 8 MB |
| `tub` | [TUB](https://www.tub.pt), Braga | None named | Transportes Urbanos de Braga | 8 MB |
| `smtuc` | [SMTUC](https://www.smtuc.pt), Coimbra | None named | Município de Coimbra | 20 MB |
| `tcb` | [TCB](https://tcbarreiro.pt), Barreiro | None named | TCB | 8 MB |
| `horarios-do-funchal` | [Horários do Funchal](https://www.horariosdofunchal.pt) | None named | Horários do Funchal | 20 MB |
| `siga` | [Rede SIGA](https://siga.madeira.gov.pt), Madeira | None named | Rede SIGA | 60 MB |
| `mobicascais` | [MobiCascais](https://mobi.cascais.pt), Cascais buses (mirror) | None named | MobiCascais | 8 MB |
| `vamus` | [Vamus Algarve](https://vamus.pt) buses (mirror) | None named | Vamus Algarve | 8 MB |
| `a-onda` | [A Onda](https://aonda.pt/), Lagos (mirror) | None named | A Onda (Lagos) | 8 MB |
| `vai-e-vem` | [Vai e Vem](https://vamusalgarve.pt/#/pt/portimao/notices), Portimão (mirror) | None named | Vai e Vem (Portimão) | 8 MB |
| `giro` | [GIRO](https://vamusalgarve.pt/#/pt/albufeira/schedules), Albufeira (mirror) | None named | GIRO (Albufeira) | 8 MB |
| `proximo-faro` | [Próximo](https://www.proximo.pt/pt/), Faro (mirror) | None named | Próximo (Faro) | 8 MB |
| `apanha-me` | Apanha-me!, Loulé (mirror) | None named | Apanha-me! (Loulé) | 8 MB |
| `circuito-olhao` | Circuito Olhão (mirror, not official) | None named | Circuito Olhão | 8 MB |
| `sobe-e-desce` | Sobe e Desce, Tavira (mirror, not official) | None named | Sobe e Desce (Tavira) | 8 MB |

The title of each passage carries the attribution, and its `url` is the site of the operator. Only the operators with a Creative Commons licence are marked as cleared for commercial use. The feeds of `stcp` and `metro-porto` are the last zip of their dataset on the Porto open data portal. A feed that has ended gives no departure: its passage says on which date the published timetable expired, and cites the operator's own page of times.

MobiCascais, Vamus Algarve and the Algarve town services publish their feeds only as Google Drive links, which are not stable. evidencia reads the copy that the [Mobility Database](https://mobilitydatabase.org) hosts, which is a mirror; the operator is the source. The mirrored copies for Rodoviária do Lis and RMTEJO have one stop and are expired, so those operators are not registered. The Mobility Database marks the feeds of Circuito Olhão and Sobe e Desce as not official. The feeds of Vai e Vem, GIRO and Próximo are valid from 1 January 2027: before that day their passages give that date and no departures of the present day.

A feed can be published before its first day. evidencia keeps the copy that it holds until the new one starts. With no earlier copy, as on a first run, the passages say from when the timetable is valid, and the departures of today can be missing.

For `cp`, a question can name a train service as people say it: Alfa Pendular (`AP`), Intercidades (`IC`), Regional (`R`), InterRegional (`IR`) and Urbano (`U`). "Próximo Alfa Pendular para o Porto" gives the next departures of that service only, each with its station of origin.

### How a timetable is read

A source is asked only about a question that asks for a timetable: the next or the first departures, at what time, which lines, the stops of a line, whether there is a train to somewhere, or a journey "de A a B". A transport word and a stop name are not enough, and a question about a strike, a price or history gets no passage. A question that names a vehicle the operator does not have, such as "barco" for a bus company, gets no passage unless it names the operator.

Stop names match without accents and capitals, and "estação", "apeadeiro" and "paragem" are ignored. A part of a name matches too: "Santa Apolónia" finds Lisboa Santa Apolonia. A stop named by a common word, such as Parque or Hospital, needs "estação" or "paragem" before it, or the name of the operator. When several stops match equally, the passage lists them and gives no time. With a line, evidencia takes the stops of that name that the line serves, and answers for each one by its name. A line that serves none of them is said, with their names. Stops with the same name are one stop. A departure to a destination is a direct one: evidencia does not plan a journey with a change.

The source does not answer a different question from the one asked:

- Days and hours are honoured: "amanhã", "depois de amanhã", "no fim de semana", "no sábado às 18h", "antes das 9h", a date, or a fixed holiday such as "no Natal". A question about the past, or with a day or an hour that evidencia cannot read, such as "na Páscoa", gets no passage.
- A destination that is not a stop of the operator, or that no trip reaches directly, is said in the passage.
- A list that is empty because of a line or a train service names it.

Times are in the time zone of the feed, which is Lisbon, Madeira or the Azores. A holiday of the timetable is known only from the exceptions in `calendar_dates.txt` of the feed. A feed with `frequencies.txt` or another time zone is refused as a fault. A call that the feed marks as without pickup or drop-off is not offered.

No question waits for a download. The first question for an operator starts the download and the build of its index in the background, and the source is `unavailable`, with "a carregar horários" in the log, until the index is ready. That wait does not pause the source. A program that asks one question and exits gets no timetable. evidencia keeps the index for one day, or less when the feed ends sooner, builds the next one in the background while the old one answers, and keeps the documents of one question for one minute. A build that fails is tried again after 60 seconds, and the source keeps the index it has. With `data_dir`, the zip is kept in `<data_dir>/gtfs`: the service starts to build from it when it starts, and downloads it again only when the server says that it changed. A cached file that cannot be used is downloaded again, and a data directory that cannot be written only logs a warning.

Each operator also has a cap on what its zip unpacks to: 100 MB, or more for Carris, STCP and Rede SIGA. Most feeds build in less than 5 seconds. Carris takes about 30 seconds.

`python scripts/gtfs_index.py cp` builds one index and prints its size, time and memory.

### Add a feed

Add one line to `FEEDS` in `evidencia/sources/gtfs.py`, with the name, the operator, the zip URL, the licence and the site, and a row to the table above:

```python
feed("tub", "TUB", "https://www.tub.pt/developer/gtfs/feed/tub.zip", NO_LICENCE, "https://www.tub.pt"),
```

## When a source fails

A source that does not complete a request in `source_timeout` seconds (default 10), or that returns an error, adds no passages. evidencia tries it again in the next round. The other sources and the collection still answer. The response names the failed source:

```json
"sources": [
  {"name": "docs", "kind": "collection", "candidates": 2, "duplicates": 0, "error": null},
  {"name": "wikidata", "kind": "remote", "candidates": 0, "duplicates": 0, "error": "unavailable"}
]
```

`error` is `fault` when the source replied in a form evidencia could not use, or evidencia's code for that source failed; the traceback is in the log. For `unavailable`, the log has the cause. When the source answers in a later round, `error` is `null`.

After 3 failures of the service in a row, evidencia pauses the source for 60 seconds. A failure of the service is a connection error, a timeout, a challenge that no solver passed, an empty or rate-limited WHOIS reply, or an HTTP status of 429 or 500 and above. A reply that evidencia cannot decode, such as invalid JSON, fails only its own question and does not count.

A fault neither pauses the source nor clears a run of failures. evidencia writes an `ERROR` line with the traceback, and counts it in `faults` of the source health, apart from `failures`. A source keeps an older reference list when reading the new one ends in a fault, and tries again after 60 seconds.

During the pause, the source returns `unavailable` at once and sends no request. After the pause, one request tries the service, and the others return `unavailable` until it ends. When it fails, the pause starts again. When it succeeds, the count of failures goes back to zero. `GET /v1/sources` gives the `health` of each enabled source, as in [the API reference](api.md#sources).

A request cannot name a collection that has the name of a source in the same request. It returns 422.

## Licence obligations

The licence of a source applies to the text that you show from it:

- Show the `url` of each passage that an answer uses. This gives the attribution that CC BY-SA asks for.
- An answer that copies text from a CC BY-SA source carries the share-alike terms.
- Do not use `arquivo.pt` in a commercial product. Its terms forbid commercial use.
- evidencia does not clear `gov.pt`, `geoapi.pt`, `ipma`, `dados.gov.pt`, `vies`, `dns.pt`, `dgeg`, `carris-metropolitana`, `rtp-noticias`, `dadosabertos.cascais.pt`, `dadosabertos.cm-agueda.pt`, `dadosabertos.cm-porto.pt`, `transparencia.sns.gov.pt` or `iefp` for commercial use. Read the terms of each service before you use it in a product. For the catalogues, the licence of each dataset applies to the data in it.
- Name the operator of a timetable, which the title of its passages does. evidencia clears only the timetables with a Creative Commons licence for commercial use.

---
[← Documents](documents.md) · [Home](index.md) · [Agents →](agents.md)
