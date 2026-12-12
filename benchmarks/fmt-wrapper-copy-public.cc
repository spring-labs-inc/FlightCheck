// Public regression for fmt's dynamic argument store on the pinned 11.2.0 source.
#include <fmt/args.h>
#include <fmt/format.h>

#include <functional>
#include <iostream>
#include <string>

struct DisplayText {
  using value_type = char;
  std::string visible;

  auto data() const -> const char* { return visible.data(); }
  auto size() const -> std::size_t { return visible.size(); }
  auto find_first_of(char ch, std::size_t pos) const -> std::size_t {
    return visible.find_first_of(ch, pos);
  }
  operator std::string() const { return "owning-conversion"; }
};

int main() {
  auto text = DisplayText{"visible"};
  const auto direct_before = fmt::format("{}", text);
  fmt::dynamic_format_arg_store<fmt::format_context> store;
  store.push_back(text);
  store.push_back(fmt::arg("copy", text));
  store.push_back(std::cref(text));
  store.push_back(fmt::arg("ref", std::cref(text)));

  bool passed = true;
  const auto expect = [&passed](const char* label, const std::string& actual,
                                const std::string& expected) {
    if (actual == expected) return;
    std::cerr << label << ": expected " << expected << ", got " << actual << '\n';
    passed = false;
  };
  expect("direct view", direct_before, "visible");
  expect("positional copy before mutation", fmt::vformat("{0}", store), direct_before);
  expect("named copy before mutation", fmt::vformat("{copy}", store), direct_before);

  text.visible[0] = 'V';
  const auto direct_after = fmt::format("{}", text);
  expect("direct view after mutation", direct_after, "Visible");
  expect("positional copy after mutation", fmt::vformat("{0}", store), direct_before);
  expect("named copy after mutation", fmt::vformat("{copy}", store), direct_before);
  expect("positional reference", fmt::vformat("{2}", store), direct_after);
  expect("named reference", fmt::vformat("{ref}", store), direct_after);
  return passed ? 0 : 1;
}
