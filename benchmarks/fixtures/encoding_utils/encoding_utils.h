#ifndef AI_TEST_STUDIO_ENCODING_UTILS_H
#define AI_TEST_STUDIO_ENCODING_UTILS_H

#include <cstdint>
#include <string>

std::string caesar_cipher(const std::string& text, int shift);
std::string run_length_encode(const std::string& text);
std::string hex_encode(const std::string& data);
std::uint32_t fnv1a_hash(const std::string& text);
bool is_valid_parentheses(const std::string& text);

#endif
