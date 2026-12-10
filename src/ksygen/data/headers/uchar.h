/* ksygen built-in header: char16_t and char32_t for C (types only). */
#ifndef KSYGEN_UCHAR_H
#define KSYGEN_UCHAR_H

#ifndef __cplusplus
typedef __UINT_LEAST16_TYPE__ char16_t;
typedef __UINT_LEAST32_TYPE__ char32_t;
#if defined(__STDC_VERSION__) && __STDC_VERSION__ >= 202311L
typedef unsigned char char8_t;
#endif
#endif

#endif
