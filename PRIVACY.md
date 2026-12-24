# Privacy

Panchasutra keeps your data on this computer, in `%LOCALAPPDATA%\Panchasutra\data`. There is no account, no advertising
and no usage tracking.

To work, the app contacts these services, which see your internet address as any website does:

- **Yahoo Finance and NSE:** prices, stock lists and holidays.
- **Google News and Wikipedia:** headlines and a short description of a company, when you open its research note.
- **Your broker**, if you connect one: your keys and login go to that broker and nowhere else, with the names of the
  stocks you follow.
- **api.ipify.org:** only when you press "Show my public IP".
- **GitHub:** only if you switch on the backup to a repository of your own.
- **Your own Google script:** only if you set up the daily email.

**Scripts shared with the maker.** Some builds send the indicators, trade setups and screeners you create to the app
maker's private repository. Such a build says so before anything is sent. What is sent: the script, its name, when you
changed it, the app's version and a random number for the installation. Your prices, trades, notes, capital and broker
details are never sent. Settings > My indicators and strategies shows whether your build does this and what was sent.

**Broker keys** are encrypted by Windows for your Windows account and can be removed in the broker's panel ("Delete my
keys"). Also delete the API app on your broker's website if you stop using it.

**The log** (`engine.log`) can hold stock names, error messages and folder names with your Windows user name. It is not
sent anywhere.

**Uninstalling** asks whether your data should be deleted too.
