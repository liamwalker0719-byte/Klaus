# Klaus on your desktop (Rainmeter)

A dashboard widget: today's classes, Canvas work due this week, and an orange banner when a
class today or tomorrow is cancelled. Klaus does the reading (`dashboard.py`); the widget shows
what he serves at `http://localhost:47400/dashboard/...`, every 5 minutes. Click **KLAUS** on
the widget to refresh now.

It looks like the violet core page: the same dark background, thin violet border and colours, and
a small violet core beside KLAUS that follows what he's doing (violet standing by, cyan listening,
orange thinking, cyan speaking), read from `http://localhost:47400/state` every second. The core
pictures are in `Klaus\@Resources` (made by `core_orb.py`).

## 1. Connect your calendars (in `E:\Klaus\.env`)

- **Google Calendar (your classes):** Google Calendar on the web > Settings (gear) > click your
  calendar on the left > **Integrate calendar** > copy **Secret address in iCal format**.

      CALENDAR_ICS_URLS=https://calendar.google.com/calendar/ical/.../basic.ics

  Several calendars: put the links on one line, separated by spaces. Keep these links private:
  anyone with one can read that calendar.

- **Canvas (what's due):** Canvas > **Calendar** > **Calendar Feed** (bottom right) > copy the link.

      CANVAS_CALENDAR_FEED=https://<your school>.instructure.com/feeds/calendars/user_....ics

Restart Klaus. Check it in a browser: http://localhost:47400/dashboard/today

## 2. Install the widget

With Rainmeter installed, in PowerShell:

    Copy-Item -Recurse -Force E:\Klaus\rainmeter\Klaus "$HOME\Documents\Rainmeter\Skins\"

Then Rainmeter > **Refresh all**, and load **Klaus > Dashboard > Dashboard.ini**. Drag it where
you want it (right-click > Settings > Position to lock it). Run the Copy-Item again after
updates to the skin.

## Cancelled classes

The banner shows when a class event in your calendar is marked cancelled, or its title says
"cancelled" / "no class". If a professor only announces it on Canvas, add "cancelled" to that
class in Google Calendar and the banner shows it.

## If it says "Klaus isn't running"

The widget needs Klaus running (he starts with Windows if you set that up). The dashboard is part
of his interface server: `KLAUS_UI = True` in `config.py`.
