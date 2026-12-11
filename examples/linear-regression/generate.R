# Example edurandom script: each student gets their own regression dataset.
#
# edurandom calls generate() once per student:
#   seed    - an integer unique to this student and activity. Use it (or rely
#             on it already being set) for all randomness.
#   student - a list; student$key is a stable pseudonymous id.
#   params  - a list of values the teacher set for this activity.
#   outdir  - a folder. Everything you write here goes to the student,
#             except files under outdir/key/, which only teachers see.
#
# Try it locally without edurandom:
#   source("generate.R"); d <- tempfile(); dir.create(d)
#   generate(seed = 1, student = list(key = "test"), params = list(), outdir = d)
#   list.files(d, recursive = TRUE)

generate <- function(seed, student, params, outdir) {
  set.seed(seed)
  n <- if (is.null(params$n)) 50 else as.integer(params$n)

  intercept <- round(runif(1, 1, 5), 1)
  slope <- round(runif(1, 0.5, 3), 2)
  x <- round(runif(n, 0, 10), 2)
  y <- round(intercept + slope * x + rnorm(n, sd = 2), 2)

  write.csv(data.frame(x = x, y = y), file.path(outdir, "data.csv"), row.names = FALSE)

  writeLines(c(
    "Your personal dataset is in data.csv.",
    "",
    sprintf("It has %d rows. Fit a simple linear regression of y on x and report the estimated slope.", n)
  ), file.path(outdir, "README.md"))

  dir.create(file.path(outdir, "key"))
  fit <- lm(y ~ x)
  write.csv(
    data.frame(
      student = student$key,
      true_intercept = intercept,
      true_slope = slope,
      fitted_slope = round(unname(coef(fit)[2]), 4)
    ),
    file.path(outdir, "key", "answers.csv"),
    row.names = FALSE
  )
}
