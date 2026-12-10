#include <curl/curl.h>
#include <openssl/ssl.h>
#include <stdint.h>
#include <string.h>

typedef int (*read_status)(void *, int);
struct response {
  CURL *curl;
  read_status accept;
  void *state;
};

static size_t read_header(char *data, size_t size, size_t count, void *userdata)
{
  struct response *response = userdata;
  size_t length = size * count;
  if ((length == 2 && memcmp(data, "\r\n", 2) == 0) ||
      (length == 1 && data[0] == '\n')) {
    long status = 0;
    curl_easy_getinfo(response->curl, CURLINFO_RESPONSE_CODE, &status);
    if (!response->accept(response->state, (int)status)) return 0;
  }
  return length;
}

static CURLcode configure_tls(CURL *curl, void *context, void *unused)
{
  (void)curl;
  (void)unused;
  /* HTTP/1.0 permits an EOF-delimited response. libcurl still checks an
     explicit Content-Length when the peer omits the TLS close notification. */
  SSL_CTX_set_options(context, SSL_OP_IGNORE_UNEXPECTED_EOF);
  return CURLE_OK;
}

_Static_assert(sizeof(curl_off_t) == sizeof(int64_t), "Pony progress callback uses I64");

int zml_request(const char *url, const char *auth, const char *form, const char *proxy,
                const char *ca_file, const char *ca_dir, int clear_ca_dir, int native_ca,
                const char *agent, long connect_seconds, long stall_seconds, long min_rate, long total_seconds,
                curl_write_callback append, read_status accept, void *state,
                int bound, curl_xferinfo_callback progress, void *selection, int *http)
{
  CURL *curl = curl_easy_init();
  if (!curl) return -4;
  struct curl_slist *headers = curl_slist_append(NULL, auth);
  int result = -4;
  if (!headers) goto done;
#define SET(option, value) \
  do { if (curl_easy_setopt(curl, option, value) != CURLE_OK) goto done; } while (0)
  if (bound) {
    SET(CURLOPT_XFERINFODATA, selection);
    SET(CURLOPT_XFERINFOFUNCTION, progress);
    SET(CURLOPT_NOPROGRESS, 0L);
  }
  SET(CURLOPT_URL, url);
  SET(CURLOPT_PROTOCOLS_STR, "https");
  SET(CURLOPT_PROXY, proxy);
  SET(CURLOPT_HTTPHEADER, headers);
  SET(CURLOPT_FOLLOWLOCATION, 0L);
  SET(CURLOPT_SSL_VERIFYHOST, 2L);
  SET(CURLOPT_SSL_VERIFYPEER, 1L);
  SET(CURLOPT_NOSIGNAL, 1L);
  SET(CURLOPT_CONNECTTIMEOUT, connect_seconds);
  SET(CURLOPT_TIMEOUT, total_seconds);
  SET(CURLOPT_LOW_SPEED_LIMIT, min_rate);
  SET(CURLOPT_LOW_SPEED_TIME, stall_seconds);
  SET(CURLOPT_USERAGENT, agent);
  struct response response = { curl, accept, state };
  SET(CURLOPT_SUPPRESS_CONNECT_HEADERS, 1L);
  SET(CURLOPT_HEADERFUNCTION, read_header);
  SET(CURLOPT_HEADERDATA, &response);
  SET(CURLOPT_WRITEFUNCTION, append);
  SET(CURLOPT_WRITEDATA, state);
  if (form) SET(CURLOPT_POSTFIELDS, form);
  if (ca_file) SET(CURLOPT_CAINFO, ca_file);
  if (ca_dir || clear_ca_dir) SET(CURLOPT_CAPATH, ca_dir);
#ifdef _WIN32
  if (native_ca) SET(CURLOPT_SSL_OPTIONS, (long)CURLSSLOPT_NATIVE_CA);
#else
  (void)native_ca;
#endif
  const char *tls = curl_version_info(CURLVERSION_NOW)->ssl_version;
  if (tls && strncmp(tls, "OpenSSL/", 8) == 0)
    SET(CURLOPT_SSL_CTX_FUNCTION, configure_tls);
  CURLcode status = curl_easy_perform(curl);
  long code = 0;
  curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &code);
  *http = (int)code;
  if (status == CURLE_OK) result = 0;
  else if (status == CURLE_PEER_FAILED_VERIFICATION) result = -2;
  else if (status == CURLE_SSL_CACERT_BADFILE) result = -3;
  else result = -1;
done:
  curl_slist_free_all(headers);
  curl_easy_cleanup(curl);
  return result;
}
