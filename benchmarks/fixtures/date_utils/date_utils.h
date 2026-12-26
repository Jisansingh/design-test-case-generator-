#ifndef AI_TEST_STUDIO_DATE_UTILS_H
#define AI_TEST_STUDIO_DATE_UTILS_H

#include <string>

bool is_leap_year(int year);
int days_in_month(int year, int month);
bool is_valid_date(int year, int month, int day);
int day_of_year(int year, int month, int day);
std::string weekday(int year, int month, int day);

#endif
