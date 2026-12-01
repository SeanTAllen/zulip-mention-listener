#include <libxml/HTMLparser.h>
#include <limits.h>
#include <string.h>

struct visitor {
  void *state;
  void (*start)(void *, const char *, const char *, const char *);
  void (*end)(void *, const char *);
};

static void start_tag(void *context, const xmlChar *name, const xmlChar **attrs)
{
  struct visitor *visitor = context;
  const char *classes = "", *id = "";
  if (attrs) {
    for (; attrs[0]; attrs += 2) {
      const char *value = attrs[1] ? (const char *)attrs[1] : "";
      if (xmlStrEqual(attrs[0], BAD_CAST "class")) classes = value;
      if (xmlStrEqual(attrs[0], BAD_CAST "data-user-id")) id = value;
    }
  }
  visitor->start(visitor->state, (const char *)name, classes, id);
}

static void end_tag(void *context, const xmlChar *name)
{
  struct visitor *visitor = context;
  visitor->end(visitor->state, (const char *)name);
}

int zml_html(const char *bytes, size_t len, void *state,
             void (*start)(void *, const char *, const char *, const char *),
             void (*end)(void *, const char *))
{
  if (len > INT_MAX) return -1;
  htmlSAXHandler sax = {0};
  sax.startElement = start_tag;
  sax.endElement = end_tag;
  struct visitor visitor = { state, start, end };
  htmlParserCtxtPtr parser = htmlCreatePushParserCtxt(
    &sax, &visitor, NULL, 0, NULL, XML_CHAR_ENCODING_UTF8);
  if (!parser) return -1;
  htmlCtxtUseOptions(parser, HTML_PARSE_NONET | HTML_PARSE_NOERROR | HTML_PARSE_NOWARNING);
  int status = htmlParseChunk(parser, bytes, (int)len, 1);
  const xmlError *error = xmlCtxtGetLastError(parser);
  int failed = status == XML_ERR_NO_MEMORY || (error && error->level == XML_ERR_FATAL);
  htmlFreeParserCtxt(parser);
  return failed ? -1 : 0;
}
