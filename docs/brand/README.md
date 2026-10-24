# Account kit: @techengglabs

The publishing API can't edit a profile, so apply these by hand in the Instagram app:
*Profile → Edit profile*. It takes about two minutes.

## Profile picture

[`profile-picture.png`](profile-picture.png) is 1080×1080 and uses the same palette and fonts
as the reels. Instagram crops it to a circle, and everything important already sits inside that
circle. It stays legible at feed size.

## Name

```
Backend, Explained
```

The name field is searchable on Instagram, separately from the @handle. Using the series name
here helps people searching "backend" find the page, while the handle stays @techengglabs.

## Bio (126 of 150 characters)

```
Backend concepts, explained in under a minute.
APIs · databases · system design · interview prep
New reel every Mon, Wed & Fri
```

The last line matches `schedule.publish_days` in `config/settings.yaml`. Change both together.

## Settings

- **Account type:** Professional → Creator. The publishing API requires a professional account.
- **Category:** Education. Show it on the profile.
- **Link:** the GitHub repo once it's public, as social proof for a developer audience.
- **Comments:** keep them open. Every reel ends with a question meant to start a thread.
- **Posting time:** reels go out at 13:30 UTC, which is 19:00 in India, 14:30 in London and
  09:30 in New York. That catches the evening in India and the working morning in the US.
  Change it in `schedule.publish_time`.
