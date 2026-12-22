# Development progress

| Phase | State |
| --- | --- |
| 1 Read assignment, inspect environment | Done |
| 2 Architecture | Done |
| 3 Python algorithms | Done, checked against published values |
| 4 FastAPI backend | Done |
| 5 React interface | Done |
| 6 Visualizations | Done |
| 7 Simple and Technical modes | Done |
| 8 Testing Center and Learning Center | Done |
| 9 Automated tests | Done, see test_results/automated_tests.json |
| 10-11 Visual inspection and corrections | Done |
| 12 Screenshots and evidence | Done, except Wireshark |
| 13 Audit | Done |
| 14 Package | Done |

## Open item

T1 needs real Wireshark evidence: an authorised capture, at least five display filters and screenshots.

## To continue development

1. Run `setup.bat`, then `run.bat`.
2. After a change, run `run_tests.bat`. After a visual change, also run `npm run screenshots` in `frontend`.
3. A new algorithm needs a file in `backend/app/algorithms`, a route, a test and a page.
