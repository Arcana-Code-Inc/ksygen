/* ksygen built-in header: wide character types (types only). */
#ifndef KSYGEN_WCHAR_H
#define KSYGEN_WCHAR_H

#include <stddef.h>

typedef __WINT_TYPE__ wint_t;
#define WCHAR_MAX __WCHAR_MAX__
#ifdef __WCHAR_UNSIGNED__
#define WCHAR_MIN 0
#else
#define WCHAR_MIN (-__WCHAR_MAX__ - 1)
#endif

#endif
