/* ksygen built-in header: size_t, ptrdiff_t, offsetof (types only). */
#ifndef KSYGEN_STDDEF_H
#define KSYGEN_STDDEF_H

typedef __SIZE_TYPE__ size_t;
typedef __PTRDIFF_TYPE__ ptrdiff_t;
#ifndef __cplusplus
typedef __WCHAR_TYPE__ wchar_t;
#endif

#if defined(__cplusplus) && __cplusplus >= 201103L
typedef decltype(nullptr) nullptr_t;
#endif

#if defined(_MSC_VER)
typedef double max_align_t;
#elif defined(__APPLE__)
typedef long double max_align_t;
#else
typedef struct {
  long long __ksygen_ll __attribute__((__aligned__(__alignof__(long long))));
  long double __ksygen_ld __attribute__((__aligned__(__alignof__(long double))));
} max_align_t;
#endif

#ifdef __cplusplus
#define NULL nullptr
#else
#define NULL ((void *)0)
#endif

#if defined(_MSC_VER) && !defined(__clang__) && !defined(__cplusplus)
#define offsetof(type, member) ((size_t)&(((type *)0)->member))
#else
#define offsetof(type, member) __builtin_offsetof(type, member)
#endif

#endif
