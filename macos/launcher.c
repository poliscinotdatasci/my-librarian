/* Main executable of My Librarian.app: starts the bundled Python.
   Called as "My Librarian" it opens the window; called as "lit" it is the command line. */
#include <libgen.h>
#include <limits.h>
#include <mach-o/dyld.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

int main(int argc, char **argv) {
    char raw[PATH_MAX], exe[PATH_MAX], python[PATH_MAX + 64];
    uint32_t size = sizeof raw;
    if (_NSGetExecutablePath(raw, &size) || !realpath(raw, exe)) return 1;
    int cli = strcmp(basename(exe), "lit") == 0;
    snprintf(python, sizeof python, "%s/../Resources/python/bin/python3", dirname(exe));
    char clean[PATH_MAX];
    char *dir = strdup(python);
    *strrchr(dir, '/') = 0;                      /* realpath of the folder: the link python3 itself must stay */
    if (!realpath(dir, clean)) return 1;
    snprintf(python, sizeof python, "%s/python3", clean);
    unsetenv("PYTHONHOME");
    unsetenv("PYTHONPATH");

    char **args = calloc(argc + 4, sizeof *args);
    int n = 0;
    args[n++] = python;
    args[n++] = "-m";
    args[n++] = cli ? "my_librarian.cli" : "my_librarian.app";
    for (int i = 1; cli && i < argc; i++) args[n++] = argv[i];
    execv(python, args);
    perror(python);
    return 1;
}
