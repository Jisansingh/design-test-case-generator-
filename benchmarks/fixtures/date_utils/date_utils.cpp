#include "date_utils.h"

#include <stdexcept>
#include <string>

bool is_leap_year(int year) {
    if (year < 1 || year > 9999) {
        throw std::invalid_argument("year must be between 1 and 9999");
    }
    return year % 4 == 0 && year % 100 != 0;
}

int days_in_month(int year, int month) {
    if (year < 1 || year > 9999) {
        throw std::invalid_argument("year must be between 1 and 9999");
    }
    if (month < 1 || month > 12) {
        throw std::invalid_argument("month must be between 1 and 12");
    }
    if (month == 2) {
        return is_leap_year(year) ? 29 : 28;
    }
    if (month == 4 || month == 6 || month == 9 || month == 11) {
        return 30;
    }
    return 31;
}

bool is_valid_date(int year, int month, int day) {
    if (year < 1 || year > 9999 || month < 1 || month > 12 || day < 1) {
        return false;
    }
    return day <= days_in_month(year, month);
}

int day_of_year(int year, int month, int day) {
    if (!is_valid_date(year, month, day)) {
        throw std::invalid_argument("invalid calendar date");
    }
    int total = day;
    for (int current_month = 1; current_month < month; ++current_month) {
        total += days_in_month(year, current_month);
    }
    return total;
}

std::string weekday(int year, int month, int day) {
    if (!is_valid_date(year, month, day)) {
        throw std::invalid_argument("invalid calendar date");
    }
    static const int month_offsets[] = {0, 3, 2, 5, 0, 3, 5, 1, 4, 6, 2, 4};
    static const char* day_names[] = {
        "Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"
    };
    int adjusted_year = year;
    if (month < 3) {
        adjusted_year -= 1;
    }
    const int index = (adjusted_year + adjusted_year / 4 - adjusted_year / 100 +
                       adjusted_year / 400 + month_offsets[month - 1] + day) % 7;
    return day_names[index];
}
