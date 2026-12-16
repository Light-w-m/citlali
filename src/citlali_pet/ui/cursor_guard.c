/* The pet owns the only writer of our stdin pipe. A crash (including a
   forced termination) closes it even when Python cannot run its finally. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

int WINAPI WinMain(HINSTANCE instance, HINSTANCE previous, LPSTR args, int show) {
    HANDLE input = GetStdHandle(STD_INPUT_HANDLE);
    HANDLE output = GetStdHandle(STD_OUTPUT_HANDLE);
    if (GetFileType(input) != FILE_TYPE_PIPE || GetFileType(output) != FILE_TYPE_PIPE)
        return 1;

    /* An immediately restarted pet must not install its theme until the
       previous guard has finished restoring the saved Windows scheme. */
    HANDLE mutex = CreateMutexW(NULL, FALSE, L"Local\\CitlaliCursorGuard");
    if (!mutex)
        return 1;
    DWORD lock = WaitForSingleObject(mutex, 3000);
    if (lock != WAIT_OBJECT_0 && lock != WAIT_ABANDONED) {
        CloseHandle(mutex);
        return 1;
    }

    DWORD bytes;
    char reply;
    int status = 1;
    if (WriteFile(output, "R", 1, &bytes, NULL) && bytes == 1) {
        if (ReadFile(input, &reply, 1, &bytes, NULL) && bytes == 1 && reply == 'Q') {
            status = 0;  /* The pet has already restored the scheme. */
        } else {
            status = SystemParametersInfoW(SPI_SETCURSORS, 0, NULL, 0) ? 0 : 2;
        }
    }
    ReleaseMutex(mutex);
    CloseHandle(mutex);
    return status;
}
