# MindCare AI

A chat companion and self-help toolkit for students in India who are having a hard time. It is a student project that runs on your own computer.

> **In danger now, or worried about someone?** In India, call **112**. To talk to someone at any hour, call Tele-MANAS on **14416**, free of charge. More helplines, with their hours, are in [CLINICAL_DISCLAIMER.md](CLINICAL_DISCLAIMER.md).

## What it is, and what it is not

It can:

- answer in a chat with a short reply and, when it fits, a self-help exercise
- look for signs of crisis in what people write and show helplines
- score two well-known questionnaires, PHQ-9 (low mood) and GAD-7 (anxiety)
- keep a daily mood log and a journal, and point out simple patterns in them
- offer a small library of breathing, grounding and writing exercises
- show a therapist who has alerts that nobody has looked at yet

It is **not** a medical device, a diagnosis, a therapist or an emergency service. Nobody is told when an alert is raised: it is only shown on the page and on the therapist screen. Please read [CLINICAL_DISCLAIMER.md](CLINICAL_DISCLAIMER.md) before anyone uses it.

## How the parts fit together

```
 web page (5173)
   |
   |-- /api/dashboard --> dashboard-service (8006) ----+
   |                                                   |
   +-- everything else -> input-service (8001) --------+--> database
                          the gateway                       data/mindcare.db
                            |
                            |--> crisis-engine   (8005)  crisis rules
                            |--> nlp-engine      (8002)  symptoms, mood of the text
                            |--> ml-classifier   (8003)  AI model that sorts messages by topic
                            +--> protocol-engine (8004)  replies and exercises
```

The code all of them share, including the crisis rules and the helplines, is in `services/shared`. The gateway also checks for signs of crisis itself, and so does the page, so this works even when the other services are down.

## Set it up

You need:

- Python 3.11 or 3.12
- Node.js 22.12 or newer
- Git with [Git LFS](https://git-lfs.com), which downloads the AI model (about 430 MB)
- a few gigabytes of free disk space for the AI packages

**Windows (PowerShell)**

```powershell
git lfs install
git clone https://github.com/abdulwahidq39-blip/Mindcare-AI.git
cd Mindcare-AI
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt
cd frontend
npm install
cd ..
Copy-Item .env.example .env
```

**Mac or Linux**

```bash
git lfs install
git clone https://github.com/abdulwahidq39-blip/Mindcare-AI.git
cd Mindcare-AI
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
cd frontend
npm install
cd ..
cp .env.example .env
```

If you cloned the project before installing Git LFS, run `git lfs pull` in the project folder. Without the model the app still works, but it uses simple word rules and says so.

Optional: `python -m spacy download en_core_web_sm`, run with the same Python as above, lets the language service pick out names and places.

## Start it

Windows:

```powershell
.venv\Scripts\python.exe run_local.py
```

Mac or Linux:

```bash
.venv/bin/python run_local.py
```

This starts all six services and the web page, waits until they answer, and shows which optional parts are off. The first start can take a few minutes. Then open <http://127.0.0.1:5173>. Press Ctrl+C to stop everything.

Add `--no-web` to start only the services. What each part prints is saved in `data/logs`.

To start a single service, for example the gateway: `python services/input-service/main.py`.

## The therapist screen

The therapist screen stays closed until you choose a password. Open `.env`, set `THERAPIST_PASSWORD`, and start the app again. Everybody who knows this password sees the same thing: people under a random label such as "Patient 3F2A9C", their scores, and the words that raised each alert. Without signing in, you can only look at invented sample people.

## Run the tests

From the project folder, with the same Python as above:

```
python -m pip install -r requirements-dev.txt
python -m pytest
cd frontend
npm test
```

## Changing the crisis check

- **The phrases** are written by `training/build_crisis_rules.py`. Run `python training/build_crisis_rules.py services/shared/crisis_rules.json`, then copy that file to `frontend/src/crisis-rules.json`.
- **The word model** learns from `training/crisis_examples.json`. Run `python training/train_crisis_words.py` (needs `numpy`). It also depends on how the rules clean up a message, so run it again after changing them.
- **Always run both sets of tests afterwards.** They check `tests/crisis_cases.json` on the server and in the browser.

## Docker

You need Docker Compose 2.24 or newer, and the model files from Git LFS.

```
docker compose up --build
```

Then open <http://localhost>. Only this one address can be reached, and only from your own computer. The database is kept in a Docker volume. `docker compose down` stops the app and keeps the data; `docker compose down -v` also deletes the data for good.

These files have been checked by automatic tests but not yet by building the images, so tell us if something fails.

Before you open the app to other people, put it behind HTTPS. Without that, private messages cross the network as plain text, and browsers do not allow the microphone.

## Settings

All settings are optional and are explained in [.env.example](.env.example). They go in a file called `.env` in the project folder, and both `run_local.py` and Docker read it. Restart the app after a change.

If you have a `.env` from an older version, start again from the new `.env.example`, because most of the old settings no longer exist.

## Privacy

**What is stored.** After a person agrees, the app saves their chat messages and the replies, what the app made of them, alerts and the words that raised them, questionnaire answers, mood logs, journal entries and notes about exercises. It does not ask for a name, email address or phone number. A person is known by a random number, and a key in their browser opens their data. If the server cannot be reached, a mood entry waits in the browser until it can be sent.

**It is not encrypted.** Everything is in `data/mindcare.db` on the computer that runs the app. Anyone who can open that file can read it all. The `data` folder is ignored by Git; never publish or share it.

**What leaves the computer.**

- When someone speaks instead of typing in the chat, the browser's own speech recognition turns the sound into text. Some browsers, such as Chrome, send the sound to their maker for this.
- Messages go to OpenAI only if whoever runs the app sets `OPENAI_API_KEY` *and* the person turns this on. It is off by default.

**How to delete it.** A person can download or delete everything stored about them on the Settings page. To delete everybody's data, stop the app and delete the `data` folder.

Older versions kept chats in `services/input-service/mindcare.db`. The app no longer uses that file.

## Known limits

- **The crisis check misses things.** It combines known phrases with a small word model. On about a thousand test messages that were not used to build it, it missed about 1 in 5 dangerous ones, mostly hints and unusual wording, and showed a note or alert for about 3 percent of harmless ones. The test messages were written by language models, not by real people, so real results will differ.
- **English, Hindi and Hinglish only.** The crisis check knows phrases in all three. The other parts mostly understand English.
- **Nobody knows how accurate the AI model is.** The project has no test data to measure it, and no record of what it was trained on. Its percentages show how strongly it leans towards an answer, not how often it is right.
- **No clinician has reviewed the exercises or the replies.**
- **It has not been tested with patients** or in a clinical study.
- **It is meant for one computer or a small trial.** All therapists share one password, and there are no separate accounts.

## Using this code

Nobody has chosen a licence for this project yet. Until the authors add one, all rights stay with them, so ask before you copy, change or share the code.
