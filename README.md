# Sharpie Web

Sharpie Web is a full-stack, browser-based transpiler that converts POSIX shell scripts into readable Python code. It provides real-time, debounced transpilation with syntax highlighting, an interactive AST visualization, and the ability to download the generated Python output.

## Architecture

This project is structured as a full-stack monorepo designed for seamless deployment on Vercel:

- **Frontend**: React, TypeScript, Vite, Tailwind CSS v4, and Monaco Editor.
- **Backend**: FastAPI, Python 3.12+, SQLAlchemy, and JWT Authentication.
- **Transpiler**: Custom POSIX shell parser (`sharpie.py`) integrated as a background service.
- **Database**: Supports PostgreSQL (via Vercel Postgres) for production and SQLite for local development.

## Local Development

To run the application locally, you will need two separate terminals.

### 1. Start the Backend
```bash
cd backend
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
uvicorn app.main:app --reload
```
The FastAPI backend will start on `http://localhost:8000`. It will automatically use a local SQLite database (`sharpie.db`) if no `POSTGRES_URL` is provided.

### 2. Start the Frontend
```bash
cd frontend
npm install
npm run dev
```
The React frontend will start on `http://localhost:5173`.

## Vercel Deployment

This repository is pre-configured to be deployed directly to Vercel via the `vercel.json` and `build.sh` files at the root. 

### Deployment Steps:
1. Push this repository to GitHub.
2. Log into the Vercel Dashboard and click **Add New Project**.
3. Import your GitHub repository.
4. Leave the "Framework Preset" as `Other` and the root directory as `/`.
5. **Add the Database**: Before clicking deploy, go to the **Storage** tab and create a new **Vercel Postgres** database connected to this project. This will inject the `POSTGRES_URL` environment variable.
6. Click **Deploy**. 

Vercel will automatically build the React frontend into static assets and convert the FastAPI application into serverless functions. All `/api` and `/auth` routes will be securely forwarded to the Python backend.

## Features
- **Live Transpilation**: Converts shell scripts to Python instantly as you type.
- **AST Visualization**: Explore the tokenized syntax tree of your shell script line-by-line.
- **Dark Mode**: Toggleable dark and light UI themes.
- **Secure Authentication**: JWT-based login and registration system.
- **Exporting**: Download the transpiled Python output as a `.py` file.
