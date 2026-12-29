#include "httplib.h"
int amount(int n) { return n; }
int amount(double n) { return int(n); }
void price(const httplib::Request&, httplib::Response& res) { res.set_content("42","text/plain"); }
int main() {
    httplib::Server svr;
    svr.Get("/price", price);
}
