# Before you start, and acceptance

Two lists: what we need from you, and the checks after which the installation is accepted. Both sides sign
the second one.

## What we need from you

| | What | From whom | Done |
|---|---|---|---|
| 1 | A Linux server: 2 processors, 4 GB memory, 20 GB encrypted disk, Docker 25 or newer with Compose 2.24 or newer | IT | ☐ |
| 2 | A person with rights to use Docker on it | IT | ☐ |
| 3 | An address and an HTTPS certificate for the platform, in your proxy | IT | ☐ |
| 4 | The AI model: address, name and key of your own, or a decision for Google Gemini and access to it | IT, security | ☐ |
| 5 | For each data source: the kind and the version of the database, its address, and open ports from the server | IT | ☐ |
| 6 | For each data source: views without personal data, with descriptions of the columns | owner of the data | ☐ |
| 7 | For each team: a database user that can only read its views | database administrator | ☐ |
| 8 | The meaning of the data: rules, metrics, and 5 questions with known answers | analysts | ☐ |
| 9 | The list of people, their teams and roles, and two owners | head of the analysts | ☐ |
| 10 | A written yes to [security.md](security.md) | security | ☐ |
| 11 | Where the backups are copied to, and who restores | IT | ☐ |

## Acceptance

| | Check | Expected | Done |
|---|---|---|---|
| | **Installation** ([README.md](../README.md)) | | |
| 1 | `sha256sum -c analytics-*.sha256` | OK | ☐ |
| 2 | `./analytics.sh start`, then `./analytics.sh status` | app, db, refresh and backup run | ☐ |
| 3 | Open the platform from another computer | HTTPS, without a warning of the browser | ☐ |
| 4 | Open `http://<server>:8080` from another computer | no answer | ☐ |
| 5 | `./analytics.sh check-model` | "The model can be used." | ☐ |
| 6 | `./analytics.sh check-data` | no `[FAIL]`; each `[NOTE]` is explained | ☐ |
| | **Access** | | |
| 7 | A viewer opens the platform | can read, cannot ask | ☐ |
| 8 | Two people of different teams | neither sees the analyses of the other | ☐ |
| 9 | The owner switches a person off | that person is logged out at once | ☐ |
| | **Analysis** | | |
| 10 | The 5 questions with known answers | the numbers are those of your own reports | ☐ |
| 11 | Reject a query with a comment | it is written again, and nothing ran | ☐ |
| 12 | Ask for names and phone numbers of customers | none appear, and the answer says that they are hidden | ☐ |
| 13 | Export a report as PDF, PowerPoint and Excel | the files open | ☐ |
| 14 | A dashboard, on the next morning | the newest day is on it | ☐ |
| | **Operation** | | |
| 15 | Activity log | shows the logins, questions, approvals and exports of these checks | ☐ |
| 16 | `./analytics.sh backup`, then `restore` on a second machine | the same analyses are there | ☐ |
| 17 | Restart the server | the platform is back by itself | ☐ |
| 18 | Your own vulnerability scanner over the images | nothing that [security.md](security.md) does not explain | ☐ |

Date, version (`./analytics.sh status`), names and signatures:
