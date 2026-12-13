This folder is your workspace. Everything in it is kept between sessions.
Everything else on this desktop is lost when the session ends.

Geoinformatics: each space has its own folder here (for example
~/workspace/landuse-eurosat). Its notebook is copied in the first time you open
the space; after that your changes are kept. To start again from the original,
rename the folder and open a new session (the originals are in /opt/geo/spaces).

JupyterLab: http://127.0.0.1:8888/lab (shortcut on the desktop). Terminals use
the same Python as the notebooks (/opt/geo/venv).

Data and pre-trained weights are read-only in /opt/geo/data and /opt/geo/models.
The session has no Internet: to use your own data, upload it with the file
upload of the desktop's side panel (Selkies) and move it into this folder.
Large results (model checkpoints, runs/) count towards your workspace quota.
