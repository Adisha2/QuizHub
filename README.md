# QuizHub — Python Quiz Creation & Multiplayer Platform

A Flask starter project for creating quizzes, sharing public/private quizzes, importing documents, and hosting live quiz competitions.

## Features
- Registration and login
- Create, edit, delete and browse quizzes
- Public/private quiz visibility and share links
- Multiple-choice question editor
- PDF, DOCX and TXT upload with editable question drafts
- Live multiplayer rooms with PINs, invite links, synchronized questions and leaderboard
- Individual quiz results and attempt history

## Run on Windows
1. Install Python 3.10 or newer.
2. Extract this ZIP and open a terminal in the `QuizHub` folder.
3. Run:
   ```powershell
   py -m venv .venv
   .venv\\Scripts\\activate
   pip install -r requirements.txt
   python app.py
   ```
4. Open http://127.0.0.1:5000

The SQLite database is created automatically.

## Test multiplayer
Open the app in two browser profiles. Create a quiz, choose **Host live game**, then open the invite URL in another browser and join with a nickname. The host starts the game and advances questions.

## Document import note
The starter extracts text from PDF/DOCX/TXT and produces simple editable draft questions from sentence-like lines. It is not an AI-quality question generator; review and correct every draft before publishing.

## Important limitations before public deployment
- Active multiplayer rooms are held in memory and are cleared when the server restarts.
- This is a local student-project starter, not a hardened production service. Before deploying publicly, configure a strong `QUIZHUB_SECRET`, HTTPS, production server, rate limiting, email verification, password reset, moderation, and persistent room storage.
- `127.0.0.1` links only work on the same computer. Friends on other networks need the app deployed to a public server.
