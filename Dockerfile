# The web app plus R, for local development.
#
# R comes from the rocker/r-ver image, which pins the R version. Educator
# scripts run as plain Rscript subprocesses here; in production they will run
# in separate sandboxed containers instead.
FROM rocker/r-ver:4.4.2

RUN apt-get update \
    && apt-get install -y --no-install-recommends python3 python3-venv python3-pip \
    && rm -rf /var/lib/apt/lists/*

# R packages available to scripts. Add more here and rebuild, for example:
# RUN install2.r --error --skipinstalled tidyverse

ENV VIRTUAL_ENV=/opt/venv PATH=/opt/venv/bin:$PATH PYTHONUNBUFFERED=1
RUN python3 -m venv $VIRTUAL_ENV
WORKDIR /app
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY . .

EXPOSE 8000
CMD ["sh", "-c", "python manage.py migrate --noinput && python manage.py createcachetable && python manage.py runserver 0.0.0.0:8000"]
