# Daily end-of-day email: one-time setup (about 10 minutes)

How it works: every NSE trading day, the end-of-day summary reaches investinmodi@gmail.com without anyone opening the app.

- **Your PC:** if Panchasutra is running on your PC (or sitting in the tray), it sends the summary after its end-of-day scan. This is the richer version, with broker data and paper trading.
- **The cloud:** a GitHub Actions job runs the same scan in the cloud at 17:47, 18:47, 20:17 and 21:17 IST. Each run first asks whether today's summary has already gone out, so you never get two. While your PC is still working on it, the cloud job waits for it. The 21:17 run sends whatever it has.
- **The watchdog:** at about 22:30 IST, a check in your Google account looks for today's summary. If nothing went out, it emails you an alert saying what happened.

The result: on every trading day you get either the summary or an alert. On market holidays and weekends you get nothing, but special sessions such as Muhurat trading count as trading days.

## Steps

1. Sign in to Google as **investinmodi@gmail.com**. The emails will come from this account.
2. Open https://script.google.com and click **New project**. Name it "Panchasutra relay".
3. Replace everything in `Code.gs` with the contents of `Code.gs` from this folder, then save.
4. Click **Project Settings** (the gear icon). Set **Time zone** to "(GMT+05:30) India Standard Time".
5. Back in the editor, choose **setup** in the function list and click **Run**. Google asks for permission. Because it is your own script, it shows "Google hasn't verified this app": click **Advanced**, then **Go to Panchasutra relay**, then **Allow**.
6. Open **Execution log**. Copy the long **relay token** it shows. Keep it private: anyone who has it can make the script send email to you.
7. Choose **testEmail** and click **Run**. Check your inbox for "Panchasutra relay test".
8. Click **Deploy**, then **New deployment**, then the gear icon, then **Web app**:
   - Execute as: **Me**
   - Who has access: **Anyone**

   Click **Deploy** and copy the **Web app URL**.
9. In GitHub, open the repository's **Settings**, then **Secrets and variables**, then **Actions**, then **New repository secret**. Add two secrets:
   - `PS_RELAY_URL`: the Web app URL
   - `PS_RELAY_TOKEN`: the relay token
10. Make sure `.github/workflows/daily-eod.yml` is on the repository's default branch (`main`). GitHub only runs scheduled jobs from that branch.
11. Open **Actions**, then **Daily end-of-day email**, then **Run workflow**. Tick "force" and run it. A summary should arrive within about 10 minutes.
12. Optional: in Panchasutra on your own PC, open **Settings**, then **Email**, and paste the same URL and token. Your PC's summary will then go first whenever the PC is on.

## Later

- **To change who receives it:** Project Settings → Script properties → `RECIPIENTS`. Separate several addresses with commas.
- **After editing `Code.gs`:** Deploy → Manage deployments → edit (pencil icon) → Version: New version → Deploy. The URL stays the same.
- **If you lose the token:** run `setup` again. It keeps the same token and shows it in the log.
- **Limit:** a free Gmail account can send to 100 recipients a day from scripts. One summary a day uses 1.
