# From Cloud to Edge: AI in Action (Documentary Script)

Running time 06:18 (narration 956 words, about 152 words per minute including pauses). Three chapters after a hook and a context scene; captions are provided as a subtitle track and as `CloudAI_Documentary.srt`.

## 00:00–00:27  ·  Hook

**Visuals.** Night skyline of the campus; a phone types a question to TUF Assist; a cited answer appears in 1.4 s; the journey diagram (device → campus edge → cloud → MLOps pipeline) with a travelling data packet; title card.

**Narration.**

- `00:01` Two in the morning. Exams start in six hours.
- `00:05` A student in Faisalabad types a question into the university portal.
- `00:08` Less than two seconds later, an answer appears, with its source.
- `00:12` Behind that answer is a journey: through a campus edge server, a cloud region, and a pipeline that keeps the model honest.
- `00:20` This is the story of that journey.

## 00:27–01:00  ·  Context

**Visuals.** Campus line drawing and a 12,000-student counter; three service cards (TUF Assist, EarlyAlert, LibraryVision) with mini demos; five requirement tiles light up as they are named.

**Narration.**

- `00:28` The University of Faisalabad wants artificial intelligence to help twelve thousand students, their advisors, and its library.
- `00:35` Three services are planned. TUF Assist: a chatbot that answers student questions, day and night.
- `00:41` EarlyAlert: a model that spots students who may need academic support, while there is still time to help.
- `00:48` And LibraryVision, which tags scanned books and archive images.
- `00:51` Every design choice is judged on five requirements: latency, privacy, performance, availability, and budget.

## 01:00–01:34  ·  Chapter 1: Build and train in the cloud

**Visuals.** A cloud-region frame draws in; own servers are struck out; the ML lifecycle appears as five managed services; three platforms scored by our weighted matrix (Vertex AI 4.25, Azure ML 4.10, SageMaker AI 3.95); a reproducible run record.

**Narration.**

- `01:01` Our journey starts in the cloud, on a managed machine learning platform.
- `01:04` Instead of running its own servers, the team uses the whole lifecycle as services: notebooks, training jobs, experiment tracking, a model registry, and prediction endpoints.
- `01:14` We compared three platforms: Google's Vertex AI, Amazon SageMaker AI, and Azure Machine Learning.
- `01:20` Weighted against the university's needs, Vertex AI scored highest, with Azure a close second.
- `01:25` Managed does not mean hands-off. Every training run records its data version, code, and settings, so any model can be rebuilt and explained.

## 01:34–02:24  ·  Continued

**Visuals.** CPU cores with branching work, a GPU grid lighting in waves, a TPU systolic array passing data; cost per training run by hardware (L4 Spot ≈ $0.24 vs H100 $2.71); EarlyAlert trains in under a second on a CPU; GPU memory bars show 4-bit weights fitting one 24 GB L4.

**Narration.**

- `01:35` Training needs the right engine.
- `01:37` A CPU has a few powerful cores, built for varied, branching work.
- `01:42` A GPU has thousands of simpler cores that multiply matrices in parallel, which is exactly what neural networks need.
- `01:49` A TPU goes further: a grid of multipliers that passes data from cell to cell.
- `01:54` But the biggest chip is not always the best buy. Fine-tuning LibraryVision on one L4 GPU, with Spot capacity, costs about 24 cents a run. An H100 finishes 19 minutes sooner, at 12 times the price.
- `02:07` EarlyAlert learns from tables of numbers, and trains in under a second on an ordinary CPU.
- `02:14` For the chatbot, four-bit quantisation shrinks an eight billion parameter model until it fits, with room to spare, on a single twenty-four gigabyte GPU.

## 02:24–03:19  ·  Chapter 2: Deploy, watch and improve

**Visuals.** A request travels through the API gateway and validator (a malformed request bounces with 422); the router splits traffic 90/10 with hashed logs; replicas scale with demand; real laptop load-test numbers; a canary rollout with automatic rollback and the blast-radius comparison.

**Narration.**

- `02:25` A trained model only matters when someone can ask it a question.
- `02:29` Every request passes an API gateway that checks the student's university login, then a validator that rejects malformed input before it reaches a model.
- `02:38` A router sends most traffic to the approved model and a small share to a challenger. Every answer is logged with its model version, but never with a student's identity.
- `02:47` When demand rises, the platform adds replicas. When it falls, they are removed.
- `02:51` We built a working version of this API and load-tested it on a laptop. A single small server process answered about three hundred and eighty requests a second, around one hundred and fifty times the busiest advisor traffic we expect.
- `03:04` New versions roll out step by step. In our simulation, a faulty model was caught at the first five-percent step and rolled back automatically, after reaching about 11 requests. A big-bang release would have exposed 905.

## 03:19–04:09  ·  Continued

**Visuals.** A model ages as terms pass; the MLOps assembly line with ten stations and quality gates; three EarlyAlert models fail the fairness gate; a human review approves only a supervised pilot; drift meters rise while accuracy stays flat.

**Narration.**

- `03:20` Models age. Students change, courses change, and the data drifts.
- `03:24` MLOps turns model building into an assembly line: ingest, validate, train, track, evaluate, register, approve, deploy, monitor, and retrain.
- `03:32` Between the stages stand quality gates.
- `03:35` In our experiments, all three EarlyAlert models were accurate, but none passed the fairness gate: each found struggling students in one group more often than in another. So nothing was promoted automatically.
- `03:46` A human review approved only a supervised pilot, because these predictions affect real students.
- `03:54` After deployment, monitors watch for drift. When a new learning platform changed how activity was recorded, the input alarms fired, but accuracy barely moved. So the team learned to watch outcomes, not just inputs, before paying to retrain.

## 04:09–05:01  ·  Chapter 3: Pay less, move closer

**Visuals.** A running cost meter; three always-on GPUs; the week timeline with autoscaling and night scale-to-zero; cache, Spot and storage tiers; the optimisation waterfall from about $2,024 to $721 a month; the managed-API comparison and the privacy premium.

**Narration.**

- `04:10` Cloud AI is billed by the second, so idle time is wasted money.
- `04:14` Keeping three GPUs running all month would cost about 1,500 dollars.
- `04:18` Autoscaling follows the rhythm of campus life: more replicas at noon, fewer at night, and none at all in the small hours, when a compact model on the campus server answers instead.
- `04:28` Add a cache for repeated questions, Spot capacity for training, and storage that moves to cheaper tiers as it ages.
- `04:34` Together, these measures cut the whole platform's monthly bill from about 2,000 to about 720 dollars, well inside the budget, while ninety-nine percent of answers still start within one and a half seconds.
- `04:46` A managed API would cost less still, about 155 dollars a month, but it would send student questions to an outside model that can be retired within months. So we pay a premium of about 240 dollars for privacy and control.

## 05:01–05:48  ·  Continued

**Visuals.** The edge–cloud continuum from phone to regional cloud; trade-off arrows; tasks fly to their tiers; a latency race (38 ms at the edge vs 4.7 s via the cloud); a WAN outage where the campus keeps working and the sync queue drains when the link returns.

**Narration.**

- `05:02` Not everything should travel to the cloud.
- `05:04` The edge to cloud continuum runs from the phone in a student's hand, through gateways and a campus server, to data centres far away.
- `05:11` Each step closer to the user is faster and more private, but has less computing power.
- `05:16` So each task is placed where it fits best. Raw student records and raw scans stay on campus; heavy training stays in the cloud.
- `05:24` Tagging a library scan at the edge takes about 38 milliseconds. Sending the full image to the cloud can take 4.7 seconds.
- `05:30` And when the internet fails, the campus keeps working. In one simulated semester with nine outages, the edge still answered almost a third of the questions asked offline, advisors never lost their risk list, and two thousand library scans were tagged that would otherwise have waited.

## 05:48–06:18  ·  Ending and credits

**Visuals.** The whole system assembles; the five requirements receive evidence and a tick; return to the 2 a.m. answer; title and credits.

**Narration.**

- `05:49` Put together, the journey looks like this.
- `05:52` Models are trained centrally, served where latency and privacy demand, watched constantly, and paid for only when they work.
- `05:59` That two a.m. answer took less than two seconds. Behind it, the cloud and the edge worked as one.

## Credits

- A documentary by Abdullah Azhar (2023-BS-AI-150), Hassan (2023-BS-AI-176), Rihab (2023-BS-AI-177), Ahtisham (2023-BS-AI-166) and Abdullah Mehfoz (2023-BS-AI-170).
- Cloud Computing · BS Artificial Intelligence, 7th semester · The University of Faisalabad. Submitted to Ms. Maryam Tanveer.
- Data: synthetic. Results: our own local simulations (04_Simulation). Prices: official list prices checked 10 December 2026.
