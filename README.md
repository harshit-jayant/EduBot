# EduBot

EduBot is a syllabus-focused learning assistant for school students. It helps students ask questions against approved textbook content, get source-based answers, and continue learning with teacher and admin controls.

This project is built around one rule: answers should stay grounded in approved study material instead of open-web guesses.

## Why this project exists

Schools often need AI support without losing academic control. EduBot gives:

- students a safe, curriculum-aligned learning assistant,
- teachers visibility into learner activity and assessments,
- admins control over textbooks, user accounts, and content approval,
- an optional local Ollama model for explanation generation without depending on external APIs.

## Main features

### Student experience

- sign in with a student account,
- select an assigned class,
- ask questions about textbook content,
- get answers with chapter/page references,
- read approved study PDFs,
- view question history,
- complete quizzes and practice assessments,
- raise support tickets.

### Teacher experience

- view assigned students and class progress,
- review assessment performance,
- create quizzes and question papers,
- monitor submissions,
- access the same restricted textbook assistant.

### Admin experience

- upload PDF textbooks,
- assign students and teachers to classes,
- manage school accounts,
- generate password reset links,
- review and resolve support tickets,
- control which books are approved for learning.

## Project architecture

```mermaid
flowchart LR
    Browser[Web App] --> Flask[Flask API]
    Flask --> SQLite[(SQLite DB)]
    Flask --> Uploads[Approved PDF Books]
    Flask -. optional .-> Ollama[Local Ollama Model]
    Flask --> Browser
```

The app is a single Flask service. The browser loads the UI from the server and communicates with JSON endpoints for login, chat, books, assessments, user management, and tickets.

## Project structure

| File | Purpose |
|---|---|
| `server.py` | Main Flask backend, database setup, auth, textbook search, chat logic, quizzes, tickets, and API routes. |
| `app.js` | Frontend logic for login, dashboards, chat, assessments, books, and admin management. |
| `index.html` | Main HTML shell for the app. |
| `style.css` | UI styling for the app. |
| `ingest_books.py` | Script to index PDF textbook content into the SQLite FTS database. |
| `edubot.db` | Local SQLite database with users, books, chat history, quiz data, and support tickets. |
| `uploads/` | Approved textbook PDFs stored locally. |
| `requirements.txt` | Python dependencies for the project. |
| `monitoring/` | Prometheus and Grafana configuration files for metrics and observability. |
| `uploads.dvc` and `.dvc/` | DVC metadata for tracking large data files. |
| `Dockerfile` | Container definition for running the app in Docker. |
| `docker-compose.yml` | Local container setup with app, Prometheus, and Grafana services. |
| `.dockerignore` | Ignores local artifacts from Docker build context. |
| `presentation.html` | Slide deck for demo/presentation use. |

## Tech stack

- Python 3.12+
- Flask
- SQLite with FTS5 search
- PDF parsing via `pypdf`
- Excel import via `openpyxl`
- Optional local AI via Ollama
- Prometheus + Grafana monitoring
- DVC for large data tracking

## Getting started

### 1. Install dependencies

```powershell
cd "path\to\EduBot"
pip install -r requirements.txt
```

### 2. Start the app locally

```powershell
python server.py
```

Then open:

```text
http://localhost:5000
```

### 3. Optional: enable Ollama-generated answers

Install Ollama and pull the default model:

```powershell
ollama serve
ollama pull llama3.2:3b
```

The app will use that local model automatically if it is running.

## Environment variables

A strong secret should be set before deployment:

```powershell
$env:EDUBOT_SECRET = "replace-with-a-long-random-secret"
$env:OLLAMA_MODEL = "llama3.2:3b"
```

Do not commit real secrets to version control.

## Demo accounts

The first-time startup seeds demo users.

| Role | Email | Password |
|---|---|---|
| Student | `student@school.edu` | `password123` |
| Teacher | `teacher@school.edu` | `password123` |
| Admin | `admin@school.edu` | `password123` |

## How the app works

1. A user logs in.
2. The browser calls the Flask API.
3. The backend checks the user role and class permissions.
4. The question is searched against approved textbook chunks using SQLite FTS5.
5. If Ollama is available, the model generates a clearer explanation using the retrieved textbook context.
6. If the model is unavailable, the app falls back to direct textbook passage retrieval.
7. The answer and source references are stored in chat history.

## Core API areas

- `/api/login` and `/api/logout` — authentication
- `/api/reset-password` — password reset
- `/api/syllabus` and `/api/my-classes` — study material and class access
- `/api/chat` and `/api/chat/history` — question answering and history
- `/api/rag-status` — Ollama availability and model status
- `/api/student/books` — student textbook access
- `/api/students` — student progress and summaries
- `/api/admin/users` — admin user management
- `/api/admin/books` — textbook upload and indexing
- `/api/quizzes` — quizzes and question papers
- `/api/tickets` and `/api/admin/tickets` — support ticket workflow

## Docker support

This project includes a Docker setup for local or demo deployment.

Start it with:

```powershell
docker compose up --build
```

Then open:

```text
http://localhost:5000
```

Monitoring endpoints:

- Prometheus: http://localhost:9090
- Grafana: http://localhost:3000

## DVC and data tracking

The repository includes DVC metadata for tracking large uploaded study materials without bloating Git history.

## Troubleshooting

### App does not start

Check that:

- Python dependencies are installed,
- port 5000 is free,
- `edubot.db` is writable,
- the uploads directory exists.

### Ollama is unavailable

The app still works using direct textbook retrieval. Generated answers will only be available if Ollama is running.

### Port 5000 is in use

Change the app port or stop the conflicting service before running the app.

## Production notes

This project is suitable for local demos and controlled school deployments. Before production-scale rollout, consider:

- a stronger database backend than SQLite,
- proper secret storage,
- HTTPS behind a reverse proxy,
- session storage for multi-instance deployments,
- scheduled backups for `edubot.db` and `uploads/`.

## License

This project is intended for educational and school-demo use. Update the license file if you plan to distribute it publicly.
