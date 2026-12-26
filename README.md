# Club Organizer
[screen-capture .webm](https://github.com/user-attachments/assets/3df603d0-4f01-4235-bd40-6d806d273d06)

Runs tennis tournaments and leagues: round robins, knockouts and ladders. It makes the draw from member ratings, places every match on a court at a time the players are free, and moves matches when it rains, a court closes, a player is injured or someone does not turn up. Each player affected gets a message in English or Urdu.

An AI assistant understands requests in plain words, such as "rain tomorrow from 2pm on the outdoor courts" or "Hina is injured until Sunday". It looks up the matches and prepares the changes. **Nothing changes until a staff member applies the proposal**, so a misunderstanding costs nothing.

## How it works

1. **Draws.** Round robins use the circle method, with groups filled in snake order by rating so that each group is equally strong. Knockouts follow the standard seeding, so the top seeds meet as late as possible and receive the byes. Ladders pair neighbours, alternating between 1 and 2, 3 and 4, and 2 and 3, 4 and 5, so everyone can climb.
2. **Scheduling.** The OR-Tools CP-SAT solver places matches on courts. Every court and time holds one match. Both players must be free, a player plays at most the daily limit, rests between matches, and a knockout match waits for the matches that feed it. Earlier times are preferred.
3. **Disruptions.** Rain, closures and absences become blocked times. Only the affected matches move, and the solver prefers times close to the old ones. Matches that cannot be placed are listed with the reason.
4. **Proposals.** Every change is stored as a proposal with the moves and the messages. Applying it checks that nothing changed in the meantime and that no court or player is booked twice, then saves everything at once.
5. **Assistant.** The language model calls tools to list events, find players, check the weather and prepare proposals. It cannot apply anything. Without an AI key, a small reader still understands rain, closed courts, absences and no shows written plainly.
6. **Weather.** The free Open-Meteo forecast shows when rain is likely and how many outdoor matches fall in those hours, with a one click rain plan.
7. **Messages.** The Messages page opens WhatsApp or the e-mail app with the text ready. With a mail account under Settings, e-mail can be sent directly.

If OR-Tools cannot be loaded on a computer, a greedy scheduler with the same rules takes over.

## Run it

```
pip install -r requirements.txt
pip install ortools
python run.py demo
python run.py dashboard
```

Open http://127.0.0.1:8070. `python run.py demo` fills an empty club with 24 invented members, six courts, a round robin league and a knockout cup. The demo members have example.com e-mail addresses and no phone numbers.

Free AI keys: [Groq](https://console.groq.com/keys) or [Google Gemini](https://aistudio.google.com/apikey). Add them under Settings. They are stored only in the `.env` file of the project.

## Tests

`python -m pytest -q` checks the draws, the scheduler with and without OR-Tools, rain and no show proposals, knockout order after a move, refused stale proposals, the assistant's tool use with a fake model, and the dashboard. While the dashboard runs, `python run.py check` tests it from outside and discards every proposal it makes.

## Data

Everything is stored in `data/club.db`, a single SQLite file. Copy that file to keep a backup.
