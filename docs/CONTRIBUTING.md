# Contributing

* Work on a branch (`git switch -c feature/<name>`) and open a pull request; one other member reviews it.
* Run `pytest` before pushing; the `tests` workflow runs it again on GitHub.
* Install the hooks once: `pre-commit install` (they strip notebook outputs and block secrets).
* Never commit `.env`, passwords or app passwords. Settings for GitHub Actions go in repository secrets.
* Code goes in `src/hazard_alerts/`; notebooks only import it and read `outputs/`.
