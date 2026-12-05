// SPDX-License-Identifier: BSL-1.0
// Local interactive authentication for an explicitly configured PAM service.
#include <security/pam_appl.h>
#include <security/pam_modules.h>
#include <sys/wait.h>
#include <unistd.h>
#include <errno.h>
#include <dirent.h>
#include <fcntl.h>
#include <signal.h>
#include <spawn.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifndef RECOGNIZER
#define RECOGNIZER "/usr/local/libexec/facelock/recognize"
#endif
#ifndef LID_DIRECTORY
#define LID_DIRECTORY "/proc/acpi/button/lid"
#endif

// An absent ACPI lid directory or an empty listing is common on desktops.
static int lid_policy_allows(void) {
    DIR *lids = opendir(LID_DIRECTORY);
    if (!lids) return errno == ENOENT;
    int ok = 1;
    while (ok) {
        errno = 0;
        struct dirent *entry = readdir(lids);
        if (!entry) {
            ok = errno == 0;
            break;
        }
        if (!strcmp(entry->d_name, ".") || !strcmp(entry->d_name, "..")) continue;
        int slot = openat(dirfd(lids), entry->d_name, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
        if (slot < 0) { ok = 0; break; }
        int fd = openat(slot, "state", O_RDONLY | O_CLOEXEC);
        close(slot);
        if (fd < 0) { ok = 0; break; }
        FILE *f = fdopen(fd, "r");
        if (!f) { close(fd); ok = 0; break; }
        char state[16], extra;
        ok = fscanf(f, "state: %15s %c", state, &extra) == 1
             && !ferror(f) && strcmp(state, "open") == 0;
        fclose(f);
    }
    closedir(lids);
    return ok;
}

static int local_request(pam_handle_t *pamh, int argc, const char **argv) {
    const char *allowed_service = "facelock-local";
    if (argc == 1) {
        const char *choices[] = {"desktop=gdm-password", "desktop=kde", "desktop=hyprlock"};
        int matched = 0;
        for (size_t i = 0; i < sizeof(choices) / sizeof(*choices); ++i) {
            if (!strcmp(argv[0], choices[i])) {
                allowed_service = choices[i] + sizeof("desktop=") - 1;
                matched = 1;
                break;
            }
        }
        if (!matched) return 0;
    } else if (argc != 0) {
        return 0;
    }
    const void *service = NULL, *rhost = NULL;
    if (pam_get_item(pamh, PAM_SERVICE, &service) != PAM_SUCCESS ||
        !service || strcmp(service, allowed_service) != 0 ||
        pam_get_item(pamh, PAM_RHOST, &rhost) != PAM_SUCCESS ||
        (rhost && *(const char *)rhost)) return 0;
    const char *markers[] = {"SSH_CONNECTION", "SSH_CLIENT", "SSH_TTY", "SSHD_OPTS"};
    for (size_t i = 0; i < sizeof(markers) / sizeof(*markers); ++i) {
        if (pam_getenv(pamh, markers[i]) || getenv(markers[i])) return 0;
    }
    return lid_policy_allows();
}

PAM_EXTERN int pam_sm_authenticate(pam_handle_t *pamh, int flags, int argc,
                                   const char **argv) {
    (void)flags;
    if (!local_request(pamh, argc, argv)) return PAM_AUTH_ERR;
    const char *user = NULL;
    if (pam_get_user(pamh, &user, NULL) != PAM_SUCCESS || !user || !*user)
        return PAM_USER_UNKNOWN;

    char parent[32];
    snprintf(parent, sizeof(parent), "%ld", (long)getpid());
    char *const args[] = {(char *)RECOGNIZER, (char *)user, parent, NULL};
    char *const env[] = {"LANG=C", NULL};
    // Clear inherited signal masks so the child's alarm watchdog can fire.
    posix_spawnattr_t attr;
    sigset_t mask;
    sigemptyset(&mask);
    if (posix_spawnattr_init(&attr)) return PAM_SYSTEM_ERR;
    int error = posix_spawnattr_setsigmask(&attr, &mask);
    if (!error) error = posix_spawnattr_setflags(&attr, POSIX_SPAWN_SETSIGMASK);
    pid_t child;
    if (!error) error = posix_spawn(&child, RECOGNIZER, NULL, &attr, args, env);
    posix_spawnattr_destroy(&attr);
    if (error) return PAM_AUTHINFO_UNAVAIL;

    int status;
    pid_t waited;
    do { waited = waitpid(child, &status, 0); } while (waited < 0 && errno == EINTR);
    if (waited != child) return PAM_SYSTEM_ERR;
    return WIFEXITED(status) && WEXITSTATUS(status) == 0 ? PAM_SUCCESS : PAM_AUTH_ERR;
}

PAM_EXTERN int pam_sm_setcred(pam_handle_t *pamh, int flags, int argc,
                             const char **argv) {
    (void)pamh;
    (void)flags;
    (void)argc;
    (void)argv;
    return PAM_IGNORE;
}
