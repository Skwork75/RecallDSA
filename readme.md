# RecallDSA

A smart Data Structures and Algorithms revision platform that helps students retain problem-solving patterns through spaced repetition and personalized weekly assessments.

![Status](https://img.shields.io/badge/status-in%20development-yellow)
![Backend](https://img.shields.io/badge/backend-Django%20%7C%20DRF-092E20)
![Frontend](https://img.shields.io/badge/frontend-React-61DAFB)
![Database](https://img.shields.io/badge/database-PostgreSQL-336791)
![License](https://img.shields.io/badge/license-MIT-green)

---

## Overview

RecallDSA addresses a critical gap in the DSA learning process: **retention**. Most existing platforms focus on problem-solving volume, but fail to help learners retain the underlying patterns over time. This platform is designed to bridge that gap by combining spaced repetition, weak-topic analysis, and periodic assessments into a single, focused learning experience.

---

## Problem Statement

Despite solving hundreds of DSA problems, most students face the same challenges:

- Forgetting solutions and approaches within weeks of solving them
- Lack of a structured revision cycle for previously solved problems
- No visibility into weak topics or recurring pattern gaps
- Inability to test retention on problems they have already solved

Existing platforms provide problems and solutions, but none provide a systematic revision framework tailored to individual learning progress.

---

## Solution

RecallDSA introduces a structured retention system built around four core principles:

1. **Spaced Repetition** — Automatically schedules problem revisions based on user performance and time decay.
2. **Pattern-Based Learning** — Categorizes every problem by DSA pattern (Sliding Window, Two Pointers, Dynamic Programming, etc.) for focused practice.
3. **Weekly Assessments** — Generates timed tests every weekend based on problems solved during the week.
4. **Weak-Topic Analysis** — Identifies patterns where the user struggles and prioritizes them in future revisions.

---

## Key Features

### Core Features
- User authentication and profile management
- Curated DSA sheet browsing and bulk addition to the SM-2 revision queue
- Private/public user-owned DSA sheets with CSV, JSON, PDF, and DOCX imports
- Assessments from the full runnable catalog, selected patterns, sheets, revision queue, or custom problems
- Problem tracking with pattern-based tagging
- Select up to five tracked problems for AI-generated revision-sheet PDFs
- Personalized daily revision queue
- Spaced repetition scheduling engine
- Weekly timed assessments
- Progress dashboard with performance analytics
- Weak-topic identification and recommendations
- LeetCode public-profile connection with five most recent unique Accepted problems synced to the tracker

### Planned Features
- Peer skill matching for collaborative practice
- AI-powered hint system using LLMs
- Mobile-responsive Progressive Web App (PWA)

### LeetCode Integration

Connect a LeetCode username or public profile URL from **Settings → Integrations**. RecallDSA fetches up to 20 public recent Accepted submissions, selects the five newest unique problems, and adds them to the Problem Tracker. Dashboard visits trigger synchronization with a 15-minute successful-sync cooldown; manual sync is also available.

The integration uses LeetCode's undocumented public GraphQL API and does not request account credentials. Its recent-submission query exposes a limited window of up to 20 submissions, so a problem may be missed if more than 20 submissions occur between syncs. LeetCode may change or rate-limit this API.

### DSA Sheets and Assessments

The backend imports starter sheet definitions from local JSON files. Run the included five-problem Blind 75 example with:

```powershell
cd backend
python manage.py migrate
python manage.py seed_sheets
```

Add additional `*.json` files under `backend/revise/data/sheets/`, or pass a JSON file/directory with `python manage.py seed_sheets --path <path>`. Each file contains a sheet object with `title`, optional sheet metadata, and a `problems` array. Problem entries require `title`, `leetcode_id`, `link`, and `difficulty`; `category` is used to group entries in the sheet detail view and as the default pattern when no separate `pattern` is given. The included Blind 75 data is a five-problem sample demonstrating this format, not the full sheet.

Authenticated API endpoints:

- `GET /api/sheets/` — list accessible sheets and per-user tracked counts (`?featured=true` filters featured sheets)
- `POST /api/sheets/create/` — create a private user-owned sheet
- `POST /api/sheets/import/preview/` and `POST /api/sheets/import/confirm/` — preview and confirm CSV, JSON, PDF, or DOCX imports
- `GET /api/sheets/{slug}/` — sheet detail and problem tracking state grouped by category
- `PATCH /api/sheets/{slug}/edit/`, `DELETE /api/sheets/{slug}/delete/`, and `POST /api/sheets/{slug}/duplicate/` — manage sheets you own
- `POST /api/sheets/{slug}/problems/add/`, `POST /api/sheets/{slug}/problems/remove/`, and `PATCH /api/sheets/{slug}/problems/reorder/` — manage owned sheet membership
- `POST /api/sheets/{slug}/track-all/` — add every sheet problem to the SM-2 queue
- `POST /api/sheets/{slug}/track-selected/` — add the `problem_ids` array from the sheet
- `POST /api/assessments/preview/` and `POST /api/assessments/create/` — create an assessment with `source_type` set to `all`, `patterns`, `sheet`, `problem_set`, or `custom`
- `POST /api/problems/revision-sheet/` — generate Python solutions and at least two test cases for 1–5 tracked problem IDs

User-uploaded sheets are private by default. CSV import recognizes headers such as `Pattern`, `Problem Name`, `LeetCode ID`, and `LeetCode Link`, as well as common variants such as `Question`, `LeetCode #`, `Problem Link`, `Difficulty Level`, and camelCase names. It accepts comma, semicolon, tab, or pipe delimiters. LeetCode `/problemset/?search=<id>` links are accepted when the search ID matches the row's LeetCode ID, and original titles, IDs, links, and pattern labels are retained in the preview. Difficulty is optional; when absent it stays unspecified instead of being guessed. A row with a title but no ID or URL may use an exact catalog match to fill those fields; ambiguous matches still require confirmation. Rows sharing a LeetCode ID are imported as one problem with their pattern associations combined. Imported pattern associations are added without removing existing associations, and imports do not modify user progress or review history. Uploads are limited to 10 MB and 1,000 rows. PDF import extracts selectable text only; scanned PDFs require OCR and are rejected. Install `pypdf` in the backend environment to enable PDF imports:

```powershell
python -m pip install pypdf
```

Assessments save their selected problem membership when created, so later sheet edits do not change an existing assessment. Only catalog problems with a starter template, execution configuration, and test cases are eligible. The frontend sheet explorer is available at `/sheets`; each sheet detail page is available at `/sheets/{slug}`.

Revision-sheet generation uses a local Ollama model; selected problem data is not sent to a cloud AI service. Install Ollama from [ollama.com/download](https://ollama.com/download), start its local server, and download the default model in a terminal with `ollama pull qwen2.5-coder:0.5b`. This lightweight coding model is the default for computers with limited memory. The backend connects to `http://127.0.0.1:11434` by default. Set `OLLAMA_BASE_URL` or `OLLAMA_MODEL` in the backend environment to override these defaults. Generated answers are cached for 30 days so reused problems do not need to be generated again. Select problems on the Tracked problems page and choose **Create PDF** to download the sheet.

---

## Technology Stack

### Backend
- **Framework:** Django, Django REST Framework
- **Database:** PostgreSQL
- **Authentication:** JSON Web Tokens (JWT)
- **Language:** Python 3.10+

### Frontend
- **Library:** React 18
- **Routing:** React Router
- **Styling:** Tailwind CSS
- **State Management:** Context API
- **Data Visualization:** Recharts

### Infrastructure
- **Version Control:** Git and GitHub
- **Frontend Deployment:** Vercel
- **Backend Deployment:** Railway
- **Database Hosting:** Railway PostgreSQL

---

## System Architecture

```
+------------------+        +----------------------+        +------------------+
|                  |        |                      |        |                  |
|   React Client   | <----> |   Django REST API    | <----> |   PostgreSQL     |
|                  |  HTTPS |                      |   ORM  |                  |
+------------------+        +----------------------+        +------------------+
                                       |
                                       v
                            +----------------------+
                            |   Revision Engine    |
                            |   (Modified SM-2)    |
                            +----------------------+
```

---

## Project Structure

```
recall-dsa/
├── backend/
│   ├── recalldsa/           # Main Django project configuration
│   ├── users/               # Authentication and user management
│   ├── problems/            # Problem catalog and pattern tagging
│   ├── revisions/           # Spaced repetition scheduling logic
│   ├── assessments/         # Weekly assessment generation
│   └── requirements.txt
│
├── frontend/
│   ├── src/
│   │   ├── components/      # Reusable UI components
│   │   ├── pages/           # Route-based page components
│   │   ├── services/        # API integration layer
│   │   └── utils/           # Helper functions
│   └── package.json
│
├── docs/                    # Technical documentation
└── README.md
```

---

## Spaced Repetition Algorithm

RecallDSA uses a modified version of the SuperMemo 2 (SM-2) algorithm, adapted for programming problems:

1. When a user solves a problem, they rate their confidence on a scale of 1 to 5.
2. The system calculates the next revision interval based on:
   - Current confidence rating
   - Problem difficulty (Easy, Medium, Hard)
   - Previous revision performance
3. Revision intervals follow an exponential pattern:
   - Poor performance: 1 to 2 days
   - Moderate performance: 3 to 7 days
   - Strong performance: 14 to 30 days
4. All problems due for revision are aggregated into a weekly assessment every Saturday.

This approach mirrors cognitive science research on long-term memory formation.

---

## Development Roadmap

### Phase 1: Foundation
- [x] Repository setup and project initialization
- [ ] Database schema design and migrations
- [ ] JWT-based authentication system
- [ ] Base REST API structure

### Phase 2: Core Functionality
- [ ] Problem CRUD operations
- [ ] Pattern tagging system
- [ ] Spaced repetition engine
- [ ] Daily revision dashboard

### Phase 3: Advanced Features
- [ ] Weak-topic analysis engine
- [ ] Progress analytics and visualization
- [ ] Weekly assessment module
- [ ] Personalized recommendations

### Phase 4: Enhancements
- [x] LeetCode API integration
- [ ] Peer matching algorithm
- [ ] AI-powered hint system
- [ ] Mobile responsiveness

### Phase 5: Deployment
- [ ] Backend deployment on Railway
- [ ] Frontend deployment on Vercel
- [ ] Custom domain configuration
- [ ] CI/CD pipeline setup

---

## Target Users

- Computer Science students preparing for technical interviews
- Self-taught developers learning Data Structures and Algorithms
- Working professionals maintaining their problem-solving skills
- Candidates targeting FAANG and product-based companies

---

## Current Status

This project is in active development. Features are being built incrementally with regular commits. Detailed progress can be tracked through the repository's commit history and project board.

---

## Getting Started

Setup instructions and installation guides will be added as the project reaches its Minimum Viable Product (MVP) stage.

### Prerequisites (Planned)
- Python 3.10 or higher
- Node.js 18 or higher
- PostgreSQL 14 or higher
- Git

---

## Motivation

This project originated from a personal challenge. As a computer science student solving multiple LeetCode problems daily, I observed that consistency in solving did not translate to long-term retention. Solutions faded within weeks, and existing tools did not address this gap systematically.

RecallDSA is being built to solve this problem, not just for me, but for every learner who has felt the frustration of forgetting what they once solved.

Revision is more important than solving a problem daily.

---

## Contributing

This project is currently maintained as a solo build. Contributions, feature suggestions, and issue reports will be welcomed once the core MVP is stable.

---

## Contact

**Saurabh Kumar**  
- GitHub: [github.com/Skwork75](https://github.com/Skwork75)
- LinkedIn: [linkedin.com/in/saurabh-kumar](https://linkedin.com/in/saurabh-kumar)
- LeetCode: [leetcode.com/Saurab_h_Singh](https://leetcode.com/Saurab_h_Singh)

---

## License

This project is licensed under the MIT License. See the [LICENSE](LICENSE) file for full details.

---

**Built and maintained by Saurabh Kumar.**