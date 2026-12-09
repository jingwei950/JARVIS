/* JARVIS.app's executable (macOS). Built and signed by jarvis/core/macapp.py.
 *
 * macOS gives camera and microphone access to the app a process belongs to,
 * and asks the user only if that app's Info.plist says why it wants them.
 * Python itself has no such entry, nor does every app that may start JARVIS,
 * so JARVIS runs as a child of this tiny app: the questions say "JARVIS", and
 * the answers stay with JARVIS however it was started.
 *
 * It runs <python> <repo>/main.py <args...> in <repo>, passes on SIGINT,
 * SIGTERM and SIGHUP, and exits with the child's status.
 * JARVIS_PYTHON and JARVIS_REPO are given at compile time (-D).
 */
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/wait.h>
#include <unistd.h>

extern char **environ;
static pid_t child = 0;

static void pass_on(int sig) {
    if (child > 0) kill(child, sig);
}

int main(int argc, char **argv) {
    char script[4096];
    snprintf(script, sizeof script, "%s/main.py", JARVIS_REPO);
    if (chdir(JARVIS_REPO) != 0) { perror("JARVIS: cd " JARVIS_REPO); return 1; }

    char **args = calloc((size_t)argc + 3, sizeof(char *));
    if (!args) return 1;
    args[0] = JARVIS_PYTHON;
    args[1] = script;
    for (int i = 1; i < argc; i++) args[i + 1] = argv[i];

    setenv("JARVIS_IN_APP", "1", 1);
    signal(SIGINT, pass_on);
    signal(SIGTERM, pass_on);
    signal(SIGHUP, pass_on);
    if (posix_spawn(&child, JARVIS_PYTHON, NULL, NULL, args, environ) != 0) {
        perror("JARVIS: start " JARVIS_PYTHON);
        return 1;
    }
    int status = 0;
    while (waitpid(child, &status, 0) < 0) {
        /* interrupted by a signal we passed on: keep waiting */
    }
    if (WIFEXITED(status)) return WEXITSTATUS(status);
    return 128 + (WIFSIGNALED(status) ? WTERMSIG(status) : 0);
}
