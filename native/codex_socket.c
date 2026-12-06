#include <curl/curl.h>
#include <stddef.h>

CURL *zml_codex_connect(const char *unix_path, const char *url)
{
  CURL *socket = curl_easy_init();
  if (!socket) return NULL;
  if (curl_easy_setopt(socket, CURLOPT_URL, url) != CURLE_OK ||
      curl_easy_setopt(socket, CURLOPT_PROXY, "") != CURLE_OK ||
      curl_easy_setopt(socket, CURLOPT_NOSIGNAL, 1L) != CURLE_OK ||
      curl_easy_setopt(socket, CURLOPT_CONNECTTIMEOUT_MS, 5000L) != CURLE_OK ||
      curl_easy_setopt(socket, CURLOPT_CONNECT_ONLY, 1L) != CURLE_OK ||
      (unix_path && curl_easy_setopt(socket, CURLOPT_UNIX_SOCKET_PATH,
                                    unix_path) != CURLE_OK) ||
      curl_easy_perform(socket) != CURLE_OK) {
    curl_easy_cleanup(socket);
    return NULL;
  }
  return socket;
}
