# Cloud Architecture Patterns Lab

Boys Group 1, SE-415 Cloud Computing, The University of Faisalabad.
A small lab that tests six cloud architecture patterns on one computer. No cloud account is needed and all data is synthetic.

## Run it

Needs Python 3.9 or newer.

```
pip install -r requirements.txt
python run_all.py              # everything, about 1.5 minutes
python run_all.py --quick      # one trial per web server test, about 30 seconds
python -m unittest discover -s tests -v
```

Each run overwrites `results/results.json` and the charts in `results/`.

## Files

| File | Pattern | Type |
|---|---|---|
| `patterns/p1_workload_distribution.py` | 1. Workload distribution | Real HTTP servers and load balancer on localhost |
| `patterns/p2_resource_pooling.py` | 2. Resource pooling | Model |
| `patterns/p34_scaling.py` | 3. Dynamic scalability, 4. Elastic capacity | Model, minute by minute |
| `patterns/p5_cloud_bursting.py` | 5. Cloud bursting | Model |
| `patterns/p6_redundant_storage.py` | 6. Redundant storage | Real files in three folders |
| `charts.py` | Draws the result charts | |
| `tests/test_patterns.py` | 12 automatic tests | |
| `video_source/` | Scripts that drew and narrated the documentary | |

## Notes

- Web server timings change a little on every computer. The report uses the saved `results/results.json`.
- The number of failures with health checks but no retry varies most, because it depends on how soon after the crash the next check runs.
- Demand curves and prices are assumptions. They are at the top of each file.
- `video_source/` also needs `cairocffi`, `kokoro-onnx`, `soundfile`, FFmpeg, the Inter font and the Kokoro voice files.
