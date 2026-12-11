# edurandom R harness.
#
# Usage: Rscript run_generate.R <script.R> <input.R> <outdir>
#
# input.R is written by edurandom and defines one list, `edurandom_input`,
# with elements seed, student and params. The harness loads the educator's
# script, then calls generate(seed, student, params, outdir). The script
# writes its files into outdir. No extra R packages are needed.

args <- commandArgs(trailingOnly = TRUE)
if (length(args) != 3) {
  stop("usage: run_generate.R <script.R> <input.R> <outdir>")
}
script_path <- args[[1]]
input_env <- new.env()
sys.source(args[[2]], envir = input_env)
input <- input_env$edurandom_input
outdir <- args[[3]]

# Pin the random number generator so results do not change if R's defaults do.
RNGkind(kind = "Mersenne-Twister", normal.kind = "Inversion", sample.kind = "Rejection")

env <- new.env(parent = globalenv())
sys.source(script_path, envir = env)
if (!exists("generate", envir = env, inherits = FALSE) || !is.function(env$generate)) {
  stop("The script must define a function called generate(seed, student, params, outdir).")
}

seed <- as.integer(input$seed)
set.seed(seed)
params <- if (is.null(input$params)) list() else input$params

env$generate(seed = seed, student = input$student, params = params, outdir = outdir)
invisible(NULL)
