# edurandom

Per-student datasets for your LMS. An educator writes an R or Python script that generates data; each student who opens the activity in Moodle gets their own files, seeded from their identity, so everyone has different numbers and the teacher has an answer key for each of them.

edurandom is an [LTI 1.3](https://www.imsglobal.org/spec/lti/v1p3) tool, so it plugs into Moodle (and later Canvas, Blackboard and Brightspace) as an "External tool" activity.

> **Status:** works end to end on your own machine. Educators sign up, upload R or Python scripts and preview them; a Moodle launch gives each student their own files. On the live site, every script runs in its own throwaway Vercel Sandbox VM with no network and no access to the app's secrets. Locally, scripts run without a sandbox, so only run scripts you trust.

## Writing a script

A script is one R or Python file that defines `generate()`. In R:

```r
generate <- function(seed, student, params, outdir) {
  set.seed(seed)
  n <- if (is.null(params$n)) 50 else params$n
  x <- runif(n, 0, 10)
  y <- 2 + 1.5 * x + rnorm(n)
  write.csv(data.frame(x, y), file.path(outdir, "data.csv"), row.names = FALSE)

  dir.create(file.path(outdir, "key"))   # files in key/ are only shown to teachers
  write.csv(data.frame(student = student$key, slope = 1.5), file.path(outdir, "key", "answers.csv"))
}
```

| Argument | What it is |
| --- | --- |
| `seed` | An integer unique to this student and this activity. The same student always gets the same seed. It's already passed to `set.seed()` before `generate()` runs. |
| `student` | A list. `student$key` is a stable pseudonymous id for the student (not their name). |
| `params` | A list of values set on the activity, e.g. `list(n = 100)`. |
| `outdir` | A folder. Every file you write here goes to the student, except files under `outdir/key/`, which only teachers see. An optional `README.md` is shown on the student's page. |

You can test a script in your own R session before uploading it:

```r
source("generate.R")
d <- tempfile(); dir.create(d)
generate(seed = 1, student = list(key = "test"), params = list(n = 50), outdir = d)
list.files(d, recursive = TRUE)
```

The Python version takes the same arguments (`student` and `params` are dicts, `outdir` is a path string). Python's `random` module and, if installed, NumPy's global generator are seeded for you, but it's clearer to make your own: `rng = random.Random(seed)` or `numpy.random.default_rng(seed)`.

Complete examples: [R](examples/linear-regression/generate.R) and [Python](examples/linear-regression-python/generate.py).

## Handing out ready-made files instead

Already have a handful of datasets? Upload them as a **file set**: one zip with a folder per variant.

```
variant-01/data.csv
variant-01/README.md         optional, shown as the student's instructions
variant-01/key/answers.csv   answer key, teachers only
variant-02/data.csv
variant-02/key/answers.csv
...
```

Each student who opens the activity gets the next variant in turn (variant-2 comes before variant-10) and keeps it; after the last variant it starts again from the first. Answer keys work as they do for scripts, and the answer-key CSV gets a `variant` column. Zipping the folder that holds the variant folders is fine too. Uploads on the live site are capped at 4 MB of zip, because Vercel refuses bigger requests; each variant can have up to 20 files. Moodle only tells edurandom a user id, so you can't yet choose which student gets which variant.

## Running it on your machine

You need [Docker Desktop](https://www.docker.com/products/docker-desktop/) (running) and `git`. You don't need Python or R installed: they run inside Docker.

### 1. Start everything

```sh
git clone https://github.com/MikeLydeamore/edurandom.git
cd edurandom
docker compose up
```

The first start takes 5 to 10 minutes: it downloads Moodle, installs it and creates a test course. You'll see `Moodle is ready at http://localhost:8080` in the output when it's done. Later starts take a few seconds. Leave this terminal running; press Ctrl+C to stop.

This starts:

| What | Address | Logins |
| --- | --- | --- |
| edurandom | http://localhost:8000 | sign in as `admin@example.com` / `admin`, or sign up with any email |
| Moodle | http://localhost:8080 | `admin` / `Admin1234!`, `teacher` / `moodle`, `student1`, `student2`, `student3` / `moodle` |

The Moodle has one course, **Statistics 101**, with the teacher and three students enrolled. edurandom starts with the R and Python example scripts and an activity for each, owned by the `admin@example.com` account.

### 2. Register edurandom in Moodle (once, as the Moodle admin)

1. Log in to Moodle at http://localhost:8080 as `admin` / `Admin1234!`.
2. Go to **Site administration › Plugins › Activity modules › External tool › Manage tools** (or open http://localhost:8080/mod/lti/toolconfigure.php).
3. In **Tool URL**, paste `http://localhost:8000/lti/register/` and click **Add LTI Advantage**. A dialog flashes up and closes, and an **edurandom** card appears marked *Pending*.
4. Click **Activate** on the card.
5. Click the pencil icon on the card, set **Tool configuration usage** to *Show in activity chooser and as a preconfigured tool*, and click **Save changes**.

### 3. Add an activity to the course (as the teacher)

1. Log out, then log in as `teacher` / `moodle` and open **Statistics 101**.
2. Turn on **Edit mode** (top right), click **Add an activity or resource** in any section and choose **edurandom**.
3. Click **Select content**. edurandom shows its activities; click **Use this** next to "Regression dataset (example)". The activity name fills in.
4. Click **Save and return to course**.

### 4. Open it as a student

1. Log out, log in as `student1` / `moodle`, open **Statistics 101** and click **Regression dataset (example)**.
2. You should see the instructions and a **Download data.csv** button. The file has 50 rows of `x` and `y`.
3. Log in as `student2` and do the same: the numbers are different. Open it again as `student1`: the numbers are the same as before.
4. As the teacher, the same activity shows your own dataset plus **See the whole class**, a table of everyone who has opened it with links to their data and their answer key.

### Adding your own script

1. Go to http://localhost:8000 and click **Sign up** (any email works locally; emails such as the verification link are printed in the app's terminal instead of being sent), or sign in as `admin@example.com` / `admin`.
2. On your dashboard, click **Upload a script**, give it a name, pick R or Python and choose your file.
3. Click **Create an activity with this script**, give it the title students will see, and optionally set parameters as JSON, e.g. `{"n": 100}`.
4. On the activity page, **Preview a student's data** runs the script with any seed and shows the first lines of each file, including the answer key. Try a couple of seeds.
5. In Moodle, add another edurandom activity as the teacher and pick it in **Select content**.

Once students have opened it, the activity page lists them with their files and answer keys, and **Download all answer keys (CSV)** gives one table with a row per student, ready to compare with their Moodle quiz or assignment answers. **Download all datasets (zip)** gives a folder per student with exactly the files they got plus their answer key, and a `students.csv` saying which folder is whom. Folders are named after the student when Moodle shares names with the tool (on by default with dynamic registration), otherwise after their Moodle user id. Teachers get the same table and zip from **See the whole class** inside Moodle.

If a script fails, students see a message and the teacher sees the error. If your script needs packages beyond base R or the Python standard library, add them to the `Dockerfile` (see the comment there) and run `docker compose up --build`.

### Signing in with GitHub (optional)

Email sign-up works out of the box. To add a **GitHub** button on the sign-in page:

1. Create an OAuth app at https://github.com/settings/developers with homepage `http://localhost:8000` and callback URL `http://localhost:8000/accounts/github/login/callback/`.
2. Copy `.env.example` to `.env` and put the app's client id and secret in it.
3. Run `docker compose up -d web` to restart edurandom with the keys.

Google and Microsoft work the same way; see `.env.example`. The `.env` file is ignored by git.

### Starting over

`docker compose down -v` deletes everything (both databases, Moodle, generated files). The next `docker compose up` starts fresh.

### Automated check

Two browser tests save screenshots to `dev/e2e/screenshots/`. [smoke-test.js](dev/e2e/smoke-test.js) does steps 2 to 4 on a fresh stack; [educator-test.js](dev/e2e/educator-test.js) signs up, uploads the Python example, creates an activity and previews it. They need Node.js:

```sh
cd dev/e2e && npm install playwright && npx playwright install chromium
node smoke-test.js && node educator-test.js
```

Unit tests (they include running both example scripts):

```sh
docker compose run --rm web python manage.py test tool
```

## How it works

```
Moodle ──(LTI launch: signed token with site + user id)──► edurandom (Django)
                                                             │ seed = HMAC(activity secret, site + user id)
                                                             │ first open only: Rscript or Python runs generate()
                                                             ▼
                                         stored files ──► student's page with download links
```

- **LTI**: [pylti1p3next](https://github.com/pymsglobal/pylti1p3next) handles login, launch validation, Dynamic Registration and Deep Linking. Code in `tool/lti.py`.
- **Seeds**: `tool/seeds.py`. The seed comes from Moodle's internal user id (the LTI `sub` claim), not the student number, mixed with a secret per activity so students can't work out each other's data.
- **Running scripts**: `tool/runner.py`, with small harnesses in `runner/r/` and `runner/python/`. Files are generated on first open and kept, so later opens are instant. On Vercel each run happens in a Vercel Sandbox (see below); locally it's a plain subprocess.
- **File sets**: `tool/filesets.py` checks the uploaded zip (size, file count, no paths that leave the zip) and hands each student a variant. Students' files point at the variant's stored files, so nothing is copied.
- **Educator pages**: `tool/educator.py` (dashboard, upload, preview, answer keys), with sign-in from [django-allauth](https://docs.allauth.org/).
- **File storage**: locally, uploaded scripts and generated files go in `media/`. When the `EDURANDOM_S3_*` variables are set (see below) they go to a private S3-compatible bucket instead, and download links send the browser to a presigned link that expires after 5 minutes.
- **Student pages**: `tool/views.py` and `tool/templates/tool/`. Students aren't logged in to edurandom; their page and downloads use signed links that expire after 8 hours (reopen from Moodle to get fresh ones).

### The script sandbox in production (Vercel Sandbox)

On Vercel, `EDURANDOM_RUNNER` defaults to `vercel` and each run gets its own [Vercel Sandbox](https://vercel.com/docs/sandbox) microVM (code in `tool/sandbox.py`):

- **Locked down**: no network (deny-all egress), nothing from the app's environment, 1 vCPU and 2 GB, a 60-second limit on the script (`EDURANDOM_RUN_TIMEOUT_SECONDS`), and the VM is destroyed afterwards. Output is limited to 20 files and 50 MB.
- **Cost**: on the Hobby plan Sandbox can't be billed. Hobby includes 5,000 sandbox creations a month (plus 5 CPU-hours and 420 GB-hours, which this won't reach first); after that, runs fail with a "try again later" message until the month resets. Students who already have their files are unaffected. Each teacher's activities get at most `EDURANDOM_RUNS_PER_TEACHER_PER_DAY` runs (default 300) so one class can't use everyone's month. On Pro, Sandbox is pay-as-you-go: set a spend limit before upgrading.
- **Packages**: runs start from one shared snapshot with R (plus the recommended packages, dplyr, tidyr, readr and ggplot2) and Python (numpy, pandas, scipy). `vercel-build.sh` builds it with `manage.py prepare_sandbox` when the recipe at the top of `tool/sandbox.py` changes.
- **Teacher packages**: on upload, edurandom reads `library()`, `require()`, `pkg::` and `import` lines (teachers can edit the list). Anything missing is installed into the shared snapshot, with the network limited to Posit Package Manager (precompiled CRAN binaries) and PyPI (wheels only), up to 15 packages per script, 90 seconds per install and 10 installs per teacher per day. Installed packages are kept when the base is rebuilt.
- **No keys**: the app authenticates with the Vercel OIDC token Vercel gives each build and request. To use real sandboxes from your own machine, set `EDURANDOM_RUNNER=vercel` plus `VERCEL_TOKEN`, `VERCEL_PROJECT_ID` and `VERCEL_TEAM_ID`.

### File storage in production (Cloudflare R2)

The deployed app keeps files in a private Cloudflare R2 bucket through [django-storages](https://django-storages.readthedocs.io/). No custom domain is needed: the bucket is never public, and the app hands out short-lived presigned links. Set these variables (on Vercel: Production and Preview):

| Variable | Value |
| --- | --- |
| `EDURANDOM_S3_BUCKET` | the bucket name |
| `EDURANDOM_S3_ENDPOINT_URL` | the bucket's S3 API URL, `https://<account id>.r2.cloudflarestorage.com` (a trailing `/<bucket>` is fine) |
| `EDURANDOM_S3_ACCESS_KEY_ID` | the R2 API token's Access Key ID |
| `EDURANDOM_S3_SECRET_ACCESS_KEY` | the R2 API token's Secret Access Key |
| `EDURANDOM_S3_REGION` | optional; defaults to `auto`, which is what R2 wants |

Preview deployments write new files under `preview/` in the same bucket, and the app never overwrites an existing object, so a preview can't change anything production made. Any other S3-compatible store (AWS S3, Backblaze B2, Tigris) works by changing these variables.

### Email in production (Resend)

edurandom sends email for two things: links to verify an educator's address and password resets. A verified address matters because Moodle's *Select content* picker only lists the activities of the edurandom account whose **verified** email matches the teacher's Moodle email.

The deployed app sends through [Resend](https://resend.com) using [django-anymail](https://anymail.dev/). Resend's free plan allows 3,000 emails a month and 100 a day, with no card; past that it stops sending rather than billing. It only delivers to other people from a domain you have verified with DNS records (SPF and DKIM), so you need a domain or subdomain you control (not `*.vercel.app`).

| Variable | Value |
| --- | --- |
| `RESEND_API_KEY` | a Resend API key with sending access only |
| `DJANGO_DEFAULT_FROM_EMAIL` | the sender, on the verified domain, e.g. `edurandom <noreply@mail.example.org>` |
| `EDURANDOM_EMAIL_VERIFICATION` | optional override: `none`, `optional` or `mandatory` |

With a key set, verification is `optional`: new accounts are sent a link straight away, nobody is locked out, and anyone without a verified address sees a "Verify your email" notice on the dashboard (and can manage addresses from their email, top right). Without a key (and no `DJANGO_EMAIL_BACKEND`), a deployed app can't send email, so verification is `none` and the password reset page can't deliver. To use another provider over SMTP instead, set `DJANGO_EMAIL_BACKEND=django.core.mail.backends.smtp.EmailBackend` plus `EMAIL_HOST`, `EMAIL_PORT`, `EMAIL_HOST_USER` and `EMAIL_HOST_PASSWORD`.

Locally, emails are printed in the terminal running the app, so you can copy the verification link from there.

### Local networking note

LTI needs Moodle and edurandom to call each other at the same addresses your browser uses (`localhost:8080` and `localhost:8000`). Inside a container `localhost` means the container itself, so `docker-compose.yml` runs two tiny `socat` forwarders that make those addresses work inside the containers too. The dev Moodle also turns off its block on requests to `localhost` (`dev/moodle/seed.php`). None of this is needed on a real server.
