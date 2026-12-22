# TUF SecureLab

An interactive Information Security laboratory for CS-418 at The University of Faisalabad.
Project member: Humna Imran, 2023-BS-AI-017.

The browser shows the interface. Python performs every calculation. Everything runs on this computer.

| Module | Content |
| --- | --- |
| A | Offline packet capture viewer and Wireshark filter guide |
| B | SHA-512, MD5, CRC32, integrity comparison, avalanche effect |
| C | Caesar, columnar transposition and Playfair, encryption and decryption |
| D | DES round function, all stages |
| E | DES key schedule, all 16 round keys |
| F | Diffie-Hellman key agreement |

## Prerequisites

- Windows 10 or 11
- Python 3.11 or newer
- Node.js 22.12 or newer (LTS)
- Internet connection for the first setup only
- Google Chrome, only for the browser tests and screenshots

## Installation

Extract the ZIP to a short path such as `C:\TUF-SecureLab`, then double-click `setup.bat`.

## Execution

Double-click `run.bat`. It starts both services, waits until they answer and opens http://127.0.0.1:5173.
To stop, close the two minimised windows named TUF SecureLab.

Each page has Load Example, Execute and Reset. Use Simple or Technical at the top to change the level of detail. "Start guided demo" on the Overview page leads through all modules in presentation order.

## Testing commands

`run_tests.bat` runs all suites and refreshes `test_results` and `project_evidence.json`. Single suites:

```
cd backend
.venv\Scripts\python.exe -m pytest

cd frontend
npm test
npm run test:e2e
```

With the application running, `npm run screenshots` in `frontend` takes the evidence screenshots again.

Test T1 (Wireshark) is done by hand. Follow the filter guide on the Traffic Analysis page and record the result in the Testing Center.

## Folder structure

```
backend/app/algorithms    One Python file for each algorithm
backend/app/api           HTTP endpoints
backend/app/services      Test cases, uploads, digest comparison
backend/app/validation    Input checks and error messages
backend/tests             Algorithm tests
tests/integration         API tests
frontend/src/pages        One page for each module
frontend/src/visualizations  SVG and matrix visualizations
frontend/e2e              Browser tests
sample_data               Synthetic capture for the viewer
screenshots               Pictures of the running application
test_results              Results of executed tests
tools                     Test runner, evidence builder, capture generator
project_evidence.json     Structured facts, outputs and test results
```

## Troubleshooting

| Problem | Solution |
| --- | --- |
| Python or Node.js was not found | Install it, then open a new window and run `setup.bat` again |
| "Python offline" at the top of the page | Open the TUF SecureLab Backend window and read the message, or run `run.bat` again |
| Port 8000 or 5173 is in use | Close the other program that uses the port, then run `run.bat` again |
| Package installation fails | Check the internet connection and run `setup.bat` again |
| Files cannot be found during setup | Extract the ZIP to a shorter path |

## Dependency and source credits

- DES tables: NIST FIPS PUB 46-3. Worked example: J. Orlin Grabbe, The DES Algorithm Illustrated.
- Hash test values: NIST FIPS 180-4 and RFC 1321.
- Diffie-Hellman: W. Diffie and M. Hellman, New Directions in Cryptography, 1976.
- Display filters: Wireshark User's Guide.
- Python: FastAPI, Uvicorn, Pydantic, python-multipart, dpkt, pytest, httpx.
- Interface: React, Vite, Tailwind CSS, Radix UI, Framer Motion, Recharts, Lucide, React Router. Base controls follow the shadcn/ui pattern.
- Fonts: Inter and JetBrains Mono, SIL Open Font License.

The algorithms are for learning only and must not protect real information.
