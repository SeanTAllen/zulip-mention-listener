#include <libxml/HTMLparser.h>
#include <limits.h>

int zml_html(const char *bytes, size_t len, void *state,
             startElementSAXFunc start, endElementSAXFunc end)
{
  if (len > INT_MAX) return -1;
  htmlSAXHandler sax = {0};
  sax.startElement = start;
  sax.endElement = end;
  htmlParserCtxtPtr parser = htmlCreatePushParserCtxt(
    &sax, state, NULL, 0, NULL, XML_CHAR_ENCODING_UTF8);
  if (!parser) return -1;
  htmlCtxtUseOptions(parser, HTML_PARSE_NONET | HTML_PARSE_NOERROR | HTML_PARSE_NOWARNING);
  int status = htmlParseChunk(parser, bytes, (int)len, 1);
  const xmlError *error = xmlCtxtGetLastError(parser);
  int failed = status == XML_ERR_NO_MEMORY || (error && error->level == XML_ERR_FATAL);
  htmlFreeParserCtxt(parser);
  return failed ? -1 : 0;
}
