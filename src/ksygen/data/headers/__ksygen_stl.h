// ksygen built-in header: size-only stubs of standard library classes, shared by <string>,
// <string_view>, <vector>, <deque>, <list>, <map>, <set>, <unordered_map>, <unordered_set>,
// and <memory>. Each class holds only bytes of the size and alignment that the selected STL
// model gives (__ksygen_stl_sizes.h, written by ksygen); ksygen keeps them as bytes. When
// the model's pointer width does not match the target, the classes are declared only.
#ifndef KSYGEN_STL
#define KSYGEN_STL

#include <cstddef>
#include <utility>
#include <__ksygen_stl_sizes.h>

#if __KSYGEN_STL_DEFINED
#define __KSYGEN_STL_BODY(name) \
  { alignas(__KSYGEN_STL_ALIGN_##name) unsigned char __ksygen_bytes[__KSYGEN_STL_SIZE_##name]; }
#else
#define __KSYGEN_STL_BODY(name)
#endif

namespace std {
template <class T> struct allocator {};
template <class CharT> struct char_traits {};
template <class T = void> struct less {};
template <class T = void> struct equal_to {};
template <class T> struct hash {};
template <class T> struct default_delete {};

template <class CharT, class Traits = char_traits<CharT>, class Allocator = allocator<CharT>>
class basic_string __KSYGEN_STL_BODY(basic_string);
using string = basic_string<char>;
using wstring = basic_string<wchar_t>;
#if defined(__cpp_char8_t)
using u8string = basic_string<char8_t>;
#endif
using u16string = basic_string<char16_t>;
using u32string = basic_string<char32_t>;

template <class CharT, class Traits = char_traits<CharT>>
class basic_string_view __KSYGEN_STL_BODY(basic_string_view);
using string_view = basic_string_view<char>;
using wstring_view = basic_string_view<wchar_t>;
#if defined(__cpp_char8_t)
using u8string_view = basic_string_view<char8_t>;
#endif
using u16string_view = basic_string_view<char16_t>;
using u32string_view = basic_string_view<char32_t>;

template <class T, class Allocator = allocator<T>>
class vector __KSYGEN_STL_BODY(vector);
template <class Allocator>
class vector<bool, Allocator> __KSYGEN_STL_BODY(vector_bool);

template <class T, class Allocator = allocator<T>>
class deque __KSYGEN_STL_BODY(deque);

template <class T, class Allocator = allocator<T>>
class list __KSYGEN_STL_BODY(list);

template <class Key, class T, class Compare = less<Key>,
          class Allocator = allocator<pair<const Key, T>>>
class map __KSYGEN_STL_BODY(map);
template <class Key, class T, class Compare = less<Key>,
          class Allocator = allocator<pair<const Key, T>>>
class multimap __KSYGEN_STL_BODY(multimap);

template <class Key, class Compare = less<Key>, class Allocator = allocator<Key>>
class set __KSYGEN_STL_BODY(set);
template <class Key, class Compare = less<Key>, class Allocator = allocator<Key>>
class multiset __KSYGEN_STL_BODY(multiset);

template <class Key, class T, class Hash = hash<Key>, class KeyEqual = equal_to<Key>,
          class Allocator = allocator<pair<const Key, T>>>
class unordered_map __KSYGEN_STL_BODY(unordered_map);
template <class Key, class T, class Hash = hash<Key>, class KeyEqual = equal_to<Key>,
          class Allocator = allocator<pair<const Key, T>>>
class unordered_multimap __KSYGEN_STL_BODY(unordered_multimap);

template <class Key, class Hash = hash<Key>, class KeyEqual = equal_to<Key>,
          class Allocator = allocator<Key>>
class unordered_set __KSYGEN_STL_BODY(unordered_set);
template <class Key, class Hash = hash<Key>, class KeyEqual = equal_to<Key>,
          class Allocator = allocator<Key>>
class unordered_multiset __KSYGEN_STL_BODY(unordered_multiset);

template <class T, class Deleter = default_delete<T>>
class unique_ptr __KSYGEN_STL_BODY(unique_ptr);
template <class T>
class shared_ptr __KSYGEN_STL_BODY(shared_ptr);
template <class T>
class weak_ptr __KSYGEN_STL_BODY(weak_ptr);
}  // namespace std

#endif
