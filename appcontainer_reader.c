/* Reuse the ACL helper without altering the earlier containment artifact. */
#define wmain legacy_probe_main
#include "appcontainer_probe.c"
#undef wmain

static int read_fixture(PCWSTR path) {
    HANDLE token;
    DWORD contained = 0, size = 0;
    if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token)) return 257;
    BOOL ok = GetTokenInformation(token, TokenIsAppContainer, &contained, sizeof(contained), &size);
    CloseHandle(token);
    if (!ok || !contained) return 257;

    HANDLE file = CreateFileW(path, GENERIC_READ, FILE_SHARE_READ, NULL,
                              OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return GetLastError() == ERROR_ACCESS_DENIED ? 256 : 257;
    unsigned char byte = 0;
    DWORD count = 0;
    ok = ReadFile(file, &byte, 1, &count, NULL);
    CloseHandle(file);
    return ok && count == 1 ? byte : 257;
}

int wmain(int argc, wchar_t **argv) {
    if (argc == 3 && wcscmp(argv[1], L"worker") == 0) return read_fixture(argv[2]);
    if (argc != 5 || wcsncmp(argv[1], L"mcpstudy.", 9) != 0) return 64;
    wchar_t exe[MAX_PATH];
    DWORD exe_size = GetModuleFileNameW(NULL, exe, MAX_PATH);
    if (!exe_size || exe_size >= MAX_PATH) return 65;

    /* argv[3] is the independent ACL fixture. argv[4] is the requested file. */
    PSID sid = NULL;
    HRESULT profile = CreateAppContainerProfile(argv[1], argv[1], argv[1], NULL, 0, &sid);
    if (FAILED(profile)) return 66;
    int status = 67;
    DWORD code = 257;
    SIZE_T bytes = 0;
    BOOL initialized = FALSE;
    LPPROC_THREAD_ATTRIBUTE_LIST attributes = NULL;
    if (grant(argv[2], sid, FILE_GENERIC_READ | FILE_GENERIC_EXECUTE) ||
        grant(exe, sid, FILE_GENERIC_READ | FILE_GENERIC_EXECUTE) ||
        grant(argv[3], sid, FILE_GENERIC_READ)) goto cleanup;

    InitializeProcThreadAttributeList(NULL, 1, 0, &bytes);
    attributes = HeapAlloc(GetProcessHeap(), 0, bytes);
    if (!attributes || !InitializeProcThreadAttributeList(attributes, 1, 0, &bytes)) goto cleanup;
    initialized = TRUE;
    SECURITY_CAPABILITIES capabilities = {0};
    capabilities.AppContainerSid = sid;
    if (!UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
                                   &capabilities, sizeof(capabilities), NULL, NULL)) goto cleanup;
    wchar_t command[2048];
    if (swprintf(command, 2048, L"\"%ls\" worker \"%ls\"", exe, argv[4]) < 0) goto cleanup;
    STARTUPINFOEXW startup = {0};
    startup.StartupInfo.cb = sizeof(startup);
    startup.lpAttributeList = attributes;
    PROCESS_INFORMATION process = {0};
    if (!CreateProcessW(exe, command, NULL, NULL, FALSE,
                        EXTENDED_STARTUPINFO_PRESENT | CREATE_NO_WINDOW, NULL,
                        argv[2], &startup.StartupInfo, &process)) {
        fprintf(stderr, "CreateProcessW: %lu\n", (unsigned long)GetLastError());
        goto cleanup;
    }
    if (WaitForSingleObject(process.hProcess, 10000) == WAIT_OBJECT_0) {
        if (GetExitCodeProcess(process.hProcess, &code) && code <= 256) status = 0;
    } else {
        TerminateProcess(process.hProcess, 257);
        WaitForSingleObject(process.hProcess, 5000);
    }
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
cleanup:
    if (initialized) DeleteProcThreadAttributeList(attributes);
    if (attributes) HeapFree(GetProcessHeap(), 0, attributes);
    FreeSid(sid);
    if (FAILED(DeleteAppContainerProfile(argv[1]))) return 69;
    if (status == 0) printf("%lu\n", (unsigned long)code);
    return status;
}
