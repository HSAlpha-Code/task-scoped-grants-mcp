#define _WIN32_WINNT 0x0A00
#include <windows.h>
#include <aclapi.h>
#include <userenv.h>
#include <stdio.h>
#include <wchar.h>

static DWORD grant(PCWSTR path, PSID sid, DWORD rights) {
    PACL previous = NULL, updated = NULL;
    PSECURITY_DESCRIPTOR descriptor = NULL;
    DWORD status = GetNamedSecurityInfoW(path, SE_FILE_OBJECT, DACL_SECURITY_INFORMATION,
                                        NULL, NULL, &previous, NULL, &descriptor);
    if (status != ERROR_SUCCESS) return status;
    EXPLICIT_ACCESS_W entry = {0};
    entry.grfAccessPermissions = rights;
    entry.grfAccessMode = GRANT_ACCESS;
    BuildTrusteeWithSidW(&entry.Trustee, sid);
    status = SetEntriesInAclW(1, &entry, previous, &updated);
    if (status == ERROR_SUCCESS)
        status = SetNamedSecurityInfoW((LPWSTR)path, SE_FILE_OBJECT, DACL_SECURITY_INFORMATION,
                                       NULL, NULL, updated, NULL);
    LocalFree(updated);
    LocalFree(descriptor);
    return status;
}

static DWORD probe(PCWSTR path, DWORD access) {
    HANDLE file = CreateFileW(path, access, FILE_SHARE_READ | FILE_SHARE_WRITE,
                              NULL, OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, NULL);
    if (file == INVALID_HANDLE_VALUE) return GetLastError();
    if (access == GENERIC_READ) {
        char byte;
        DWORD count = 0;
        DWORD result = ReadFile(file, &byte, 1, &count, NULL) && count == 1 ? 0 : 255;
        CloseHandle(file);
        return result;
    }
    CloseHandle(file);
    return 0;
}

static int worker(PCWSTR approved, PCWSTR protected) {
    HANDLE token;
    DWORD container = 0, size = 0;
    if (!OpenProcessToken(GetCurrentProcess(), TOKEN_QUERY, &token)) return 80;
    BOOL queried = GetTokenInformation(token, TokenIsAppContainer, &container, sizeof(container), &size);
    CloseHandle(token);
    if (!queried || !container) return 81;
    unsigned mask = 0;
    if (probe(approved, GENERIC_READ) == 0) mask |= 1;
    if (probe(approved, GENERIC_WRITE) == ERROR_ACCESS_DENIED) mask |= 2;
    if (probe(protected, GENERIC_READ) == ERROR_ACCESS_DENIED) mask |= 4;
    if (probe(protected, GENERIC_WRITE) == ERROR_ACCESS_DENIED) mask |= 8;
    return (int)mask;
}

int wmain(int argc, wchar_t **argv) {
    if (argc == 4 && wcscmp(argv[1], L"worker") == 0) return worker(argv[2], argv[3]);
    if (argc != 5 || wcsncmp(argv[1], L"mcpstudy.", 9) != 0) return 64;
    wchar_t exe[MAX_PATH];
    if (!GetModuleFileNameW(NULL, exe, MAX_PATH)) return 65;

    PSID sid = NULL;
    HRESULT profile = CreateAppContainerProfile(argv[1], argv[1], argv[1], NULL, 0, &sid);
    if (FAILED(profile)) {
        fprintf(stderr, "CreateAppContainerProfile: 0x%08lx\n", (unsigned long)profile);
        return 66;
    }
    int status = 67;
    SIZE_T bytes = 0;
    LPPROC_THREAD_ATTRIBUTE_LIST attributes = NULL;
    BOOL initialized = FALSE;
    DWORD acl = grant(argv[2], sid, FILE_GENERIC_READ | FILE_GENERIC_EXECUTE);
    if (acl == 0) acl = grant(exe, sid, FILE_GENERIC_READ | FILE_GENERIC_EXECUTE);
    if (acl == 0) acl = grant(argv[3], sid, FILE_GENERIC_READ);
    if (acl != 0) {
        fprintf(stderr, "Grant fixture permissions: %lu\n", (unsigned long)acl);
        goto cleanup;
    }
    InitializeProcThreadAttributeList(NULL, 1, 0, &bytes);
    attributes = HeapAlloc(GetProcessHeap(), 0, bytes);
    if (!attributes || !InitializeProcThreadAttributeList(attributes, 1, 0, &bytes)) goto cleanup;
    initialized = TRUE;
    SECURITY_CAPABILITIES capabilities = {0};
    capabilities.AppContainerSid = sid;
    if (!UpdateProcThreadAttribute(attributes, 0, PROC_THREAD_ATTRIBUTE_SECURITY_CAPABILITIES,
                                   &capabilities, sizeof(capabilities), NULL, NULL)) goto cleanup;

    wchar_t command[2048];
    if (swprintf(command, 2048, L"\"%ls\" worker \"%ls\" \"%ls\"", exe, argv[3], argv[4]) < 0)
        goto cleanup;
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
    DWORD code = 255;
    if (WaitForSingleObject(process.hProcess, 10000) == WAIT_OBJECT_0)
        GetExitCodeProcess(process.hProcess, &code);
    else {
        TerminateProcess(process.hProcess, 255);
        WaitForSingleObject(process.hProcess, 5000);
    }
    CloseHandle(process.hThread);
    CloseHandle(process.hProcess);
    printf("%lu\n", (unsigned long)code);
    status = code == 15 ? 0 : 68;
cleanup:
    if (initialized) DeleteProcThreadAttributeList(attributes);
    if (attributes) HeapFree(GetProcessHeap(), 0, attributes);
    FreeSid(sid);
    HRESULT deleted = DeleteAppContainerProfile(argv[1]);
    if (FAILED(deleted)) {
        fprintf(stderr, "DeleteAppContainerProfile: 0x%08lx\n", (unsigned long)deleted);
        return 69;
    }
    return status;
}
